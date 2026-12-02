using HarmonyLib;
using Il2CppTGK.Framework.Managers;
using Il2CppTGK.InputSystem;
using MelonLoader;
using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using UnityEngine;

namespace BlasBot;

/// <summary>
/// Controle virtual. Os botões "apertados" pelo bot são somados ao input real
/// através de patches Harmony em TODAS as sobrecargas de GetButton/GetButtonDown/
/// GetButtonUp/GetAxis (e as variantes ...01) do InputManager que recebem um InputData.
/// Os botões são identificados pelo NOME do InputData (o campo id vem 0 no jogo).
/// </summary>
internal static class InputInjector
{
    // ---------- Estado do controle virtual ----------

    private sealed class VButton
    {
        public bool Held;
        public bool PrevHeld;
        public int DownFrame = -1;   // frame em que GetButtonDown deve retornar true
        public int UpFrame = -1;
        public bool PendingDown;     // apertou e ainda ninguém leu o "down"
        public bool PendingUp;
        public int TapFramesLeft;    // >0: botão segurado por N frames e depois solto
        public bool ReleaseFirst;    // tap pedido com o botão já segurado: solta 1 frame antes
        public bool TapEnding;       // último frame do tap: solta
        public bool TapActive => TapFramesLeft > 0 || ReleaseFirst || TapEnding;
    }

    /// <summary>Bot ligado = injeta input. Desligado = jogo 100% normal.</summary>
    public static bool Enabled;

    private static readonly Dictionary<string, VButton> _buttons = new(StringComparer.OrdinalIgnoreCase);
    private static float _axisH, _axisV;

    // InputManager do jogo (capturado na primeira chamada interceptada) e máscaras dos botões
    private static InputManager _manager;
    private static readonly Dictionary<string, int> _maskByLogical = new(StringComparer.OrdinalIgnoreCase);
    private static bool _masksLogged;
    // Índices dos eixos de movimento dentro de InputSample.axes (-2 = ainda não procurado, -1 = não achado)
    private static int _axisHIdx = -2, _axisVIdx = -2, _axisEngIdx = -2;
    private static float[] _lastHumanAxes;

    // Cache: ponteiro do InputData -> nome do InputData no jogo
    private static readonly Dictionary<IntPtr, string> _ptrToName = new();

    // Diagnóstico: quantas vezes cada sobrecarga foi chamada, e com quais inputs
    private static readonly Dictionary<string, int> _callCounts = new();
    public static bool Diagnostics = true;

    // Nomes lógicos aceitos pelo protocolo -> nome do InputData no jogo
    private static readonly Dictionary<string, string> LogicalToGame = new(StringComparer.OrdinalIgnoreCase)
    {
        ["Attack"] = "Attack",
        ["Dash"] = "Dash",
        ["Jump"] = "Jump",
        ["Flask"] = "Flask",
        ["Prayer"] = "Prayer",
        ["WeaponArt"] = "Weapon Art",
        ["Interact"] = "Interact",
        ["NextWeapon"] = "Next Weapon",
        ["PrevWeapon"] = "Prev Weapon",
        ["Weapon1"] = "Change Weapon Slot 1",
        ["Weapon2"] = "Change Weapon Slot 2",
        ["Weapon3"] = "Change Weapon Slot 3",
        ["Engagement"] = "Engagement",   // suspeita: gancho do chicote (R2 no controle)
        ["ChangeWeapon"] = "Change Weapon",
    };
    private static readonly Dictionary<string, string> GameToLogical =
        LogicalToGame.ToDictionary(kv => kv.Value, kv => kv.Key, StringComparer.OrdinalIgnoreCase);

    // ---------- Inicialização ----------

    public static void ApplyPatches(HarmonyLib.Harmony harmony)
    {
        var t = typeof(InputManager);
        var self = typeof(InputInjector);
        var patched = new List<string>();

        foreach (var m in t.GetMethods(BindingFlags.Public | BindingFlags.Instance))
        {
            if (m.DeclaringType != t) continue;
            string kind = m.Name switch
            {
                "GetButton" or "GetButton01" => "Button",
                "GetButtonDown" or "GetButtonDown01" => "ButtonDown",
                "GetButtonUp" or "GetButtonUp01" => "ButtonUp",
                "GetAxis" => "Axis",
                _ => null,
            };
            if (kind == null) continue;

            var ps = m.GetParameters();
            // Só sobrecargas cujo ÚLTIMO parâmetro é o InputData: (InputData), (InputsDefinition, InputData), (string, InputData)
            if (ps.Length < 1 || ps.Length > 2 || ps[ps.Length - 1].ParameterType != typeof(InputData)) continue;

            string ret = m.ReturnType == typeof(bool) ? "Bool" : m.ReturnType == typeof(int) ? "Int" : m.ReturnType == typeof(float) ? "Float" : null;
            if (ret == null) continue;
            if (kind == "Axis" && ret != "Float") continue;
            if (kind != "Axis" && ret == "Float") continue;

            string post = $"Post_{kind}_{ret}_{ps.Length}";
            var pm = self.GetMethod(post, BindingFlags.Static | BindingFlags.NonPublic);
            if (pm == null) continue;

            string sig = $"{m.Name}({string.Join(",", ps.Select(p => p.ParameterType.Name))})";
            try
            {
                harmony.Patch(m, postfix: new HarmonyMethod(pm));
                patched.Add(sig);
            }
            catch (Exception e)
            {
                MelonLogger.Warning($"[BlasBot] Falha ao patchear {sig}: {e.Message}");
            }
        }
        MelonLogger.Msg($"[BlasBot] {patched.Count} métodos do InputManager interceptados: {string.Join(", ", patched)}");

        // Caminho principal: o InputManager pede ao wrapper (Rewired) um InputSample por frame,
        // com uma máscara de bits dos botões apertados. Somamos os bits do bot nessa máscara.
        int nw = 0;
        foreach (var wt in new[] { typeof(RewiredInputWrapper), typeof(UnityInputWrapper) })
        {
            foreach (var m in wt.GetMethods(BindingFlags.Public | BindingFlags.Instance | BindingFlags.DeclaredOnly))
            {
                if (m.Name != "ObtainInputs" || m.ReturnType != typeof(InputSample)) continue;
                try
                {
                    harmony.Patch(m, postfix: new HarmonyMethod(self.GetMethod(nameof(Post_ObtainInputs), BindingFlags.Static | BindingFlags.NonPublic)));
                    nw++;
                }
                catch (Exception e) { MelonLogger.Warning($"[BlasBot] Falha ao patchear {wt.Name}.ObtainInputs: {e.Message}"); }
            }
        }
        MelonLogger.Msg($"[BlasBot] {nw} métodos ObtainInputs interceptados");

        // Algumas ações (ex.: Engagement = R2, gancho do chicote) não têm bit nem eixo no InputSample:
        // o jogo pergunta direto ao wrapper do Rewired (IsInputDown/IsInputPressed/IsInputReleased).
        // E a tela de título usa IsAnyButtonPressed.
        int nr = 0;
        foreach (var (name, post) in new[] { ("IsInputDown", nameof(Post_IsInputDown)), ("IsInputPressed", nameof(Post_IsInputPressed)),
                                             ("IsInputReleased", nameof(Post_IsInputReleased)), ("IsAnyButtonPressed", nameof(Post_IsAnyButtonPressed)) })
        {
            foreach (var m in typeof(RewiredInputWrapper).GetMethods(BindingFlags.Public | BindingFlags.Instance | BindingFlags.DeclaredOnly))
            {
                if (m.Name != name || m.ReturnType != typeof(bool)) continue;
                try { harmony.Patch(m, postfix: new HarmonyMethod(self.GetMethod(post, BindingFlags.Static | BindingFlags.NonPublic))); nr++; }
                catch (Exception e) { MelonLogger.Warning($"[BlasBot] Falha ao patchear RewiredInputWrapper.{name}: {e.Message}"); }
            }
        }
        MelonLogger.Msg($"[BlasBot] {nr} métodos IsInput*/IsAnyButtonPressed do Rewired interceptados");
    }

    /// <summary>Lista os InputData carregados agora (para o "hello" e diagnóstico).</summary>
    public static List<string> ListInputs()
    {
        try
        {
            return Resources.FindObjectsOfTypeAll<InputData>()
                .Select(d => { try { return d.name; } catch { return null; } })
                .Where(n => !string.IsNullOrEmpty(n)).Distinct().OrderBy(n => n).ToList();
        }
        catch { return new List<string>(); }
    }

    // ---------- API usada pelo BotMod ----------

    /// <summary>Define exatamente quais botões ficam segurados (substitui o conjunto anterior).</summary>
    public static void SetHeld(IEnumerable<string> names)
    {
        var set = new HashSet<string>(names ?? Array.Empty<string>(), StringComparer.OrdinalIgnoreCase);
        foreach (var logical in LogicalToGame.Keys)
        {
            var b = Get(logical);
            if (b.TapActive) continue; // tap em andamento manda no botão
            b.Held = set.Contains(logical);
        }
    }

    public static void Tap(string name, int frames)
    {
        if (!LogicalToGame.ContainsKey(name)) return;
        var b = Get(name);
        b.ReleaseFirst = b.Held;     // já estava segurado: solta 1 frame para gerar novo "down"
        b.TapEnding = false;
        b.TapFramesLeft = Math.Max(1, frames);
    }

    public static void SetAxes(float h, float v)
    {
        _axisH = Mathf.Clamp(h, -1f, 1f);
        _axisV = Mathf.Clamp(v, -1f, 1f);
    }

    public static void ReleaseAll()
    {
        foreach (var b in _buttons.Values) { b.Held = false; b.TapFramesLeft = 0; b.ReleaseFirst = false; b.TapEnding = false; }
        _axisH = _axisV = 0;
    }

    /// <summary>Chamado uma vez por frame (OnUpdate) para calcular down/up.</summary>
    public static void Tick()
    {
        foreach (var b in _buttons.Values)
        {
            if (b.ReleaseFirst) { b.Held = false; b.ReleaseFirst = false; }
            else if (b.TapFramesLeft > 0)
            {
                b.Held = true;
                if (--b.TapFramesLeft == 0) b.TapEnding = true;
            }
            else if (b.TapEnding) { b.Held = false; b.TapEnding = false; }

            if (b.Held && !b.PrevHeld) { b.PendingDown = true; b.DownFrame = -1; }
            if (!b.Held && b.PrevHeld) { b.PendingUp = true; b.UpFrame = -1; }
            b.PrevHeld = b.Held;
        }
    }

    public static string HeldSummary()
    {
        return string.Join(",", _buttons.Where(kv => kv.Value.Held).Select(kv => "\"" + kv.Key + "\""));
    }

    public static Dictionary<string, int> TakeCallCounts()
    {
        var copy = new Dictionary<string, int>(_callCounts);
        _callCounts.Clear();
        return copy;
    }

    private static VButton Get(string logical)
    {
        if (!_buttons.TryGetValue(logical, out var b)) { b = new VButton(); _buttons[logical] = b; }
        return b;
    }

    // ---------- Lógica de consulta ----------

    private static string NameOf(InputData d)
    {
        if (d == null) return null;
        try
        {
            IntPtr p = d.Pointer;
            if (_ptrToName.TryGetValue(p, out var n)) return n;
            n = d.name ?? "";
            _ptrToName[p] = n;
            return n;
        }
        catch { return null; }
    }

    private static bool Query(string kind, string gameName)
    {
        if (gameName == null || !GameToLogical.TryGetValue(gameName, out var logical)) return false;
        if (!_buttons.TryGetValue(logical, out var b)) return false;
        int f = Time.frameCount;

        switch (kind)
        {
            case "Button":
                return b.Held;
            case "ButtonDown":
                // "down" vale para o frame inteiro em que foi lido pela primeira vez
                if (b.PendingDown) { b.PendingDown = false; b.DownFrame = f; }
                return b.DownFrame == f;
            case "ButtonUp":
                if (b.PendingUp) { b.PendingUp = false; b.UpFrame = f; }
                return b.UpFrame == f;
        }
        return false;
    }

    private static void Count(string kind, int nparams, string name)
    {
        if (!Diagnostics) return;
        string key = nparams == 0 ? kind : $"{kind}/{nparams}[{name}]";
        _callCounts.TryGetValue(key, out int c);
        _callCounts[key] = c + 1;
    }

    private static bool Button(InputManager mgr, string kind, int nparams, InputData d)
    {
        if (_manager == null && mgr != null) _manager = mgr;
        string n = NameOf(d);
        Count(kind, nparams, n);
        return Enabled && Query(kind, n);
    }

    private static void Axis(InputManager mgr, int nparams, InputData d, ref float result)
    {
        if (_manager == null && mgr != null) _manager = mgr;
        string n = NameOf(d);
        Count("Axis", nparams, n);
        if (!Enabled || n == null) return;
        // Aceita "Move Horizontal", "Move Horizontal +" etc.
        if (n.StartsWith("Move Horizontal", StringComparison.OrdinalIgnoreCase) && _axisH != 0f) result = _axisH;
        else if (n.StartsWith("Move Vertical", StringComparison.OrdinalIgnoreCase) && _axisV != 0f) result = _axisV;
    }

    // ---------- Injeção no InputSample ----------

    private static int MaskOf(string logical)
    {
        if (_maskByLogical.TryGetValue(logical, out int m) && m != 0) return m;
        string gameName = LogicalToGame[logical];
        m = 0;
        try { if (_manager != null) m = _manager.FindInputMaskByName(gameName); } catch { }
        if (m == 0)
        {
            try
            {
                var d = _manager != null ? _manager.FindInputByName(gameName) : null;
                if (d == null) d = Resources.FindObjectsOfTypeAll<InputData>().FirstOrDefault(x => x != null && x.name == gameName);
                if (d != null) m = d.mask;
            }
            catch { }
        }
        _maskByLogical[logical] = m;
        return m;
    }

    private static void LogMasksOnce()
    {
        if (_masksLogged || _manager == null) return;
        _masksLogged = true;
        var parts = LogicalToGame.Keys.Select(k => $"{k}=0x{MaskOf(k):X}");
        MelonLogger.Msg($"[BlasBot] Máscaras dos botões: {string.Join(", ", parts)}");
    }

    private static int FindAxisIndex(string prefix)
    {
        if (_manager == null) return -2;
        var tried = new List<string>();
        try
        {
            foreach (var d in Resources.FindObjectsOfTypeAll<InputData>())
            {
                if (d == null || !d.name.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) continue;
                foreach (var n in new[] { d.name, d.rawInputName, d.defaultRawInputName, d.GetInputName() })
                {
                    if (string.IsNullOrEmpty(n)) continue;
                    int id = -1;
                    try { id = _manager.FindAxisID(n); } catch { }
                    tried.Add($"{n}->{id}");
                    if (id >= 0) { MelonLogger.Msg($"[BlasBot] Eixo '{prefix}' = índice {id} (via '{n}')"); return id; }
                }
            }
            foreach (var n in new[] { prefix, prefix.Replace(" ", "") })
            {
                int id = -1;
                try { id = _manager.FindAxisID(n); } catch { }
                tried.Add($"{n}->{id}");
                if (id >= 0) { MelonLogger.Msg($"[BlasBot] Eixo '{prefix}' = índice {id} (via '{n}')"); return id; }
            }
        }
        catch { }
        MelonLogger.Msg($"[BlasBot] Eixo '{prefix}' não achado. Tentativas: {string.Join(", ", tried)}");
        return -1;
    }

    // Botões que a PESSOA aperta (bot desligado com F8): registra o nome no log para descobrirmos
    // qual ação do jogo corresponde a cada botão do controle (ex.: R2 = gancho do chicote).
    private static int _lastHuman;
    private static List<KeyValuePair<int, string>> _allMasks;

    private static void LogHumanPresses(int inputs)
    {
        int fresh = inputs & ~_lastHuman;
        _lastHuman = inputs;
        if (fresh == 0) return;
        if (_allMasks == null)
        {
            _allMasks = new List<KeyValuePair<int, string>>();
            try
            {
                foreach (var d in Resources.FindObjectsOfTypeAll<InputData>())
                {
                    try { if (d != null && d.mask != 0) _allMasks.Add(new(d.mask, d.name)); } catch { }
                }
            }
            catch { }
        }
        var names = _allMasks.Where(kv => (kv.Key & fresh) != 0).Select(kv => kv.Value).Distinct();
        MelonLogger.Msg($"[BlasBot] Você apertou: 0x{fresh:X} = {string.Join(" / ", names)}");
    }

    private static string AxesFile =>
        System.IO.Path.Combine(Environment.CurrentDirectory, "Modding", "config", "BlasBot_eixos.txt");

    /// <summary>Índice salvo em Modding/config/BlasBot_eixos.txt ("Engagement=7"), senão o padrão.</summary>
    private static int SavedAxis(string name, int fallback)
    {
        try
        {
            foreach (var line in System.IO.File.ReadAllLines(AxesFile))
            {
                var kv = line.Split('=');
                if (kv.Length == 2 && kv[0].Trim() == name && int.TryParse(kv[1].Trim(), out int i))
                {
                    MelonLogger.Msg($"[BlasBot] Eixo '{name}' = índice {i} (salvo em BlasBot_eixos.txt)");
                    return i;
                }
            }
        }
        catch { }
        return fallback;
    }

    /// <summary>Comando set_axis: define (e salva) o índice do eixo do Engagement/R2.</summary>
    public static void SetEngagementAxis(int idx)
    {
        _axisEngIdx = idx;
        try
        {
            System.IO.Directory.CreateDirectory(System.IO.Path.GetDirectoryName(AxesFile));
            System.IO.File.WriteAllText(AxesFile, $"Engagement={idx}\n");
        }
        catch { }
        MelonLogger.Msg($"[BlasBot] Eixo 'Engagement' (R2) = índice {idx} (definido pelo cliente e salvo)");
    }

    /// <summary>Eixos que a PESSOA mexe (bot desligado): mostra o índice de cada gatilho/analógico.</summary>
    private static void LogHumanAxes(Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<float> axes)
    {
        if (axes == null) return;
        int n = axes.Length;
        if (_lastHumanAxes == null || _lastHumanAxes.Length != n) _lastHumanAxes = new float[n];
        for (int i = 0; i < n; i++)
        {
            float v = axes[i];
            bool was = Mathf.Abs(_lastHumanAxes[i]) > 0.5f, now = Mathf.Abs(v) > 0.5f;
            if (now && !was) MelonLogger.Msg($"[BlasBot] Você mexeu no eixo {i} = {v:0.00}" + (i == _axisEngIdx ? " (Engagement)" : ""));
            _lastHumanAxes[i] = v;
        }
    }

    private static void Post_ObtainInputs(InputSample __result)
    {
        Count("ObtainInputs", 0, null);
        if (__result == null) return;
        if (_manager == null)
        {
            try { _manager = UnityEngine.Object.FindObjectOfType<InputManager>(); } catch { }
        }
        LogMasksOnce();
        if (!Enabled)
        {
            try { LogHumanPresses(__result.inputs); } catch { }
            try { LogHumanAxes(__result.axes); } catch { }
            return;
        }
        _lastHuman = 0;
        int add = 0;
        foreach (var kv in _buttons)
            if (kv.Value.Held) add |= MaskOf(kv.Key);
        if (add != 0)
        {
            try { __result.inputs |= add; } catch { }
        }

        if (_axisHIdx == -2) _axisHIdx = FindAxisIndex("Move Horizontal");
        if (_axisVIdx == -2) _axisVIdx = FindAxisIndex("Move Vertical");
        if (_axisEngIdx == -2) _axisEngIdx = SavedAxis("Engagement", FindAxisIndex("Engagement"));
        try
        {
            var axes = __result.axes;
            if (axes != null)
            {
                if (_axisH != 0f && _axisHIdx >= 0 && _axisHIdx < axes.Length) axes[_axisHIdx] = _axisH;
                if (_axisV != 0f && _axisVIdx >= 0 && _axisVIdx < axes.Length) axes[_axisVIdx] = _axisV;
                // R2 (gancho do chicote) é um gatilho analógico: o jogo lê como eixo, não como bit
                if (_axisEngIdx >= 0 && _axisEngIdx < axes.Length && _buttons.TryGetValue("Engagement", out var eng) && eng.Held)
                    axes[_axisEngIdx] = 1f;
            }
        }
        catch { }
    }

    // ---------- Rewired: perguntas diretas por InputData ----------
    private static void Post_IsInputDown(InputData __0, ref bool __result) { if (RewiredQuery("ButtonDown", __0)) __result = true; }
    private static void Post_IsInputPressed(InputData __0, ref bool __result) { if (RewiredQuery("Button", __0)) __result = true; }
    private static void Post_IsInputReleased(InputData __0, ref bool __result) { if (RewiredQuery("ButtonUp", __0)) __result = true; }
    private static void Post_IsAnyButtonPressed(ref bool __result)
    {
        if (Enabled && _buttons.Values.Any(b => b.Held)) __result = true;
    }
    private static bool RewiredQuery(string kind, InputData d)
    {
        string n = NameOf(d);
        Count("Rw" + kind, 1, n);
        return Enabled && Query(kind, n);
    }

    // ---------- Postfixes (um por formato de assinatura) ----------
    // _1: método(InputData)            -> InputData é __0
    // _2: método(algo, InputData)      -> InputData é __1

    private static void Post_Button_Bool_1(InputManager __instance, InputData __0, ref bool __result) { if (Button(__instance, "Button", 1, __0)) __result = true; }
    private static void Post_Button_Bool_2(InputManager __instance, InputData __1, ref bool __result) { if (Button(__instance, "Button", 2, __1)) __result = true; }
    private static void Post_ButtonDown_Bool_1(InputManager __instance, InputData __0, ref bool __result) { if (Button(__instance, "ButtonDown", 1, __0)) __result = true; }
    private static void Post_ButtonDown_Bool_2(InputManager __instance, InputData __1, ref bool __result) { if (Button(__instance, "ButtonDown", 2, __1)) __result = true; }
    private static void Post_ButtonUp_Bool_1(InputManager __instance, InputData __0, ref bool __result) { if (Button(__instance, "ButtonUp", 1, __0)) __result = true; }
    private static void Post_ButtonUp_Bool_2(InputManager __instance, InputData __1, ref bool __result) { if (Button(__instance, "ButtonUp", 2, __1)) __result = true; }

    private static void Post_Button_Int_1(InputManager __instance, InputData __0, ref int __result) { if (Button(__instance, "Button", 1, __0)) __result = 1; }
    private static void Post_Button_Int_2(InputManager __instance, InputData __1, ref int __result) { if (Button(__instance, "Button", 2, __1)) __result = 1; }
    private static void Post_ButtonDown_Int_1(InputManager __instance, InputData __0, ref int __result) { if (Button(__instance, "ButtonDown", 1, __0)) __result = 1; }
    private static void Post_ButtonDown_Int_2(InputManager __instance, InputData __1, ref int __result) { if (Button(__instance, "ButtonDown", 2, __1)) __result = 1; }
    private static void Post_ButtonUp_Int_1(InputManager __instance, InputData __0, ref int __result) { if (Button(__instance, "ButtonUp", 1, __0)) __result = 1; }
    private static void Post_ButtonUp_Int_2(InputManager __instance, InputData __1, ref int __result) { if (Button(__instance, "ButtonUp", 2, __1)) __result = 1; }

    private static void Post_Axis_Float_1(InputManager __instance, InputData __0, ref float __result) => Axis(__instance, 1, __0, ref __result);
    private static void Post_Axis_Float_2(InputManager __instance, InputData __1, ref float __result) => Axis(__instance, 2, __1, ref __result);
}

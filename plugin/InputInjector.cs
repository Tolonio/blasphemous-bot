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
/// através de patches Harmony nos métodos GetButton/GetButtonDown/GetButtonUp/GetAxis
/// do InputManager do jogo.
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

    // id do InputData -> nome lógico ("Jump", "Attack", ...)
    private static readonly Dictionary<int, string> _idToName = new();
    private static int _axisHId = int.MinValue, _axisVId = int.MinValue;
    public static readonly List<string> KnownInputs = new();

    // Diagnóstico: quantas vezes cada sobrecarga foi chamada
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
    };

    // ---------- Inicialização ----------

    public static void ApplyPatches(HarmonyLib.Harmony harmony)
    {
        var t = typeof(InputManager);
        var self = typeof(InputInjector);
        int ok = 0;

        foreach (var m in t.GetMethods(BindingFlags.Public | BindingFlags.Instance))
        {
            if (m.DeclaringType != t) continue;
            var ps = m.GetParameters();
            if (ps.Length != 1) continue;
            var p = ps[0].ParameterType;

            bool isButton = (m.Name == "GetButton" || m.Name == "GetButtonDown" || m.Name == "GetButtonUp") && m.ReturnType == typeof(bool);
            bool isAxis = m.Name == "GetAxis" && m.ReturnType == typeof(float);
            if (!isButton && !isAxis) continue;

            string post = null;
            if (p == typeof(InputData)) post = $"Post_{m.Name}_Data";
            else if (p == typeof(int)) post = $"Post_{m.Name}_Id";
            if (post == null) continue;

            try
            {
                harmony.Patch(m, postfix: new HarmonyMethod(self.GetMethod(post, BindingFlags.Static | BindingFlags.NonPublic)));
                ok++;
            }
            catch (Exception e)
            {
                MelonLogger.Warning($"[BlasBot] Falha ao patchear {m}: {e.Message}");
            }
        }
        MelonLogger.Msg($"[BlasBot] {ok} métodos do InputManager interceptados");
    }

    /// <summary>Descobre os ids dos InputData do jogo. Chamado quando o jogo já carregou.</summary>
    public static bool TryMapInputs()
    {
        if (_idToName.Count > 0) return true;
        var all = Resources.FindObjectsOfTypeAll<InputData>();
        if (all == null || all.Length == 0) return false;

        KnownInputs.Clear();
        foreach (var d in all)
        {
            string n = d.name;
            int id;
            try { id = d.id; } catch { continue; }
            KnownInputs.Add($"{n}={id}");

            foreach (var kv in LogicalToGame)
                if (kv.Value == n) _idToName[id] = kv.Key;

            if (n == "Move Horizontal +") _axisHId = id;
            if (n == "Move Vertical +") _axisVId = id;
        }
        MelonLogger.Msg($"[BlasBot] InputData encontrados ({all.Length}): {string.Join(", ", KnownInputs)}");
        return _idToName.Count > 0;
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

    private static bool Query(string method, int id)
    {
        if (!_idToName.TryGetValue(id, out var logical)) return false;
        if (!_buttons.TryGetValue(logical, out var b)) return false;
        int f = Time.frameCount;

        switch (method)
        {
            case "GetButton":
                return b.Held;
            case "GetButtonDown":
                // "down" vale para o frame inteiro em que foi lido pela primeira vez
                if (b.PendingDown) { b.PendingDown = false; b.DownFrame = f; }
                return b.DownFrame == f;
            case "GetButtonUp":
                if (b.PendingUp) { b.PendingUp = false; b.UpFrame = f; }
                return b.UpFrame == f;
        }
        return false;
    }

    private static void Count(string key)
    {
        if (!Diagnostics) return;
        _callCounts.TryGetValue(key, out int c);
        _callCounts[key] = c + 1;
    }

    // ---------- Postfixes (um por método, sem depender de __originalMethod) ----------

    private static void Post_GetButton_Data(InputData __0, ref bool __result)
    {
        Count("GetButton(InputData)");
        if (!Enabled || __result || __0 == null) return;
        int id;
        try { id = __0.id; } catch { return; }
        if (Query("GetButton", id)) __result = true;
    }

    private static void Post_GetButton_Id(int __0, ref bool __result)
    {
        Count("GetButton(int)");
        if (!Enabled || __result) return;
        if (Query("GetButton", __0)) __result = true;
    }

    private static void Post_GetButtonDown_Data(InputData __0, ref bool __result)
    {
        Count("GetButtonDown(InputData)");
        if (!Enabled || __result || __0 == null) return;
        int id;
        try { id = __0.id; } catch { return; }
        if (Query("GetButtonDown", id)) __result = true;
    }

    private static void Post_GetButtonDown_Id(int __0, ref bool __result)
    {
        Count("GetButtonDown(int)");
        if (!Enabled || __result) return;
        if (Query("GetButtonDown", __0)) __result = true;
    }

    private static void Post_GetButtonUp_Data(InputData __0, ref bool __result)
    {
        Count("GetButtonUp(InputData)");
        if (!Enabled || __result || __0 == null) return;
        int id;
        try { id = __0.id; } catch { return; }
        if (Query("GetButtonUp", id)) __result = true;
    }

    private static void Post_GetButtonUp_Id(int __0, ref bool __result)
    {
        Count("GetButtonUp(int)");
        if (!Enabled || __result) return;
        if (Query("GetButtonUp", __0)) __result = true;
    }

    private static void Post_GetAxis_Data(InputData __0, ref float __result)
    {
        Count("GetAxis(InputData)");
        if (!Enabled || __0 == null) return;
        int id;
        try { id = __0.id; } catch { return; }
        ApplyAxis(id, ref __result);
    }

    private static void Post_GetAxis_Id(int __0, ref float __result)
    {
        Count("GetAxis(int)");
        if (!Enabled) return;
        ApplyAxis(__0, ref __result);
    }

    private static void ApplyAxis(int id, ref float result)
    {
        if (id == _axisHId && _axisH != 0f) result = _axisH;
        else if (id == _axisVId && _axisV != 0f) result = _axisV;
    }
}

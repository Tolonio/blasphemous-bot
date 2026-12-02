using BlasII.ModdingAPI.Assets;
using Il2CppTGK.Game;
using Il2CppTGK.Game.Components;
using Il2CppTGK.Game.Components.Attack;
using Il2CppTGK.Game.Components.Health;
using MelonLoader;
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;
using System.Text.Json;
using UnityEngine;

namespace BlasBot;

public class BotMod : MelonMod
{
    public const int Port = 7777;
    private static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

    private BotServer _server;

    // Velocidade do jogo pedida pelo cliente (1 = normal)
    private float _desiredTimeScale = 1f;
    private bool _god;          // mantém a vida do Penitente cheia (para mapear ataques)
    private long _dmgTaken;     // dano total levado (conta também no modo invencível)
    private int _lastHp = -1;
    private int _sendEvery = 1; // envia estado a cada N frames

    // Chefe atual
    private HealthComponent _bossHealth;
    private GameObject _bossGo;
    private string _bossName = "";
    private Animator[] _bossAnimators = Array.Empty<Animator>();
    private float _nextBossSearch;

    // Hitboxes de ataque (perigos)
    private AttackHit[] _attackHits = Array.Empty<AttackHit>();
    private float _nextHitSearch;

    // Jogador
    private Vector2 _lastPlayerPos;
    private Animator _playerAnimator;
    private GameObject _lastPlayer;

    private float _nextDiag;
    private ArenaReturn _arena;
    private readonly Rings _rings = new();
    private int _bossFloor;     // vida mínima da chefe (treino: ela nunca morre de verdade). Fica até F11/comando.
    private AutoStart _auto;

    public override void OnInitializeMelon()
    {
        // Continua rodando mesmo quando a janela do jogo não está em foco
        // (você pode usar outro monitor enquanto o bot joga)
        Application.runInBackground = true;
        InputInjector.ApplyPatches(HarmonyInstance);
        _arena = new ArenaReturn(LoggerInstance);
        _auto = new AutoStart(LoggerInstance);
        _arena.AutoMode = _auto.Enabled;
        if (_auto.Enabled) _bossFloor = 400;   // treino automático: a chefe nunca morre
        _server = new BotServer(Port);
        try
        {
            _server.Start();
            LoggerInstance.Msg($"[BlasBot] Servidor ouvindo em 127.0.0.1:{Port}");
        }
        catch (Exception e)
        {
            LoggerInstance.Error($"[BlasBot] Não consegui abrir a porta {Port}: {e.Message}");
        }
    }

    public override void OnDeinitializeMelon()
    {
        Time.timeScale = 1f;
        _server?.Dispose();
    }

    public override void OnSceneWasLoaded(int buildIndex, string sceneName)
    {
        _bossHealth = null; _bossGo = null; _bossName = "";
        _bossAnimators = Array.Empty<Animator>();
        _attackHits = Array.Empty<AttackHit>();
        _playerAnimator = null; _lastPlayer = null;
        _nextBossSearch = 0; _nextHitSearch = 0;
        _rings.SceneLoaded();
        _arena?.SceneLoaded();
        _auto?.SceneLoaded(sceneName);
    }

    public override void OnUpdate()
    {
        // Atalhos de teclado (funcionam mesmo sem cliente conectado)
        if (UnityEngine.Input.GetKeyDown(KeyCode.F7)) _arena.Toggle();
        if (UnityEngine.Input.GetKeyDown(KeyCode.F6)) { _auto.Set(!_auto.Enabled); _arena.AutoMode = _auto.Enabled; }
        if (UnityEngine.Input.GetKeyDown(KeyCode.F11))
        {
            _bossFloor = 0;
            LoggerInstance.Msg("[BlasBot] Piso de vida da chefe DESLIGADO (agora ela pode morrer de verdade)");
        }
        _auto.Tick();
        if (UnityEngine.Input.GetKeyDown(KeyCode.F8))
        {
            InputInjector.Enabled = !InputInjector.Enabled;
            if (!InputInjector.Enabled) InputInjector.ReleaseAll();
            LoggerInstance.Msg($"[BlasBot] Controle do bot: {(InputInjector.Enabled ? "LIGADO" : "desligado")}");
        }
        if (UnityEngine.Input.GetKeyDown(KeyCode.F9))
        {
            _desiredTimeScale = _desiredTimeScale switch { < 1.5f => 2f, < 2.5f => 3f, < 3.5f => 5f, _ => 1f };
            LoggerInstance.Msg($"[BlasBot] Velocidade: {_desiredTimeScale}x");
        }
        if (UnityEngine.Input.GetKeyDown(KeyCode.F10))
        {
            _god = !_god;
            LoggerInstance.Msg($"[BlasBot] Modo invencível: {(_god ? "LIGADO" : "desligado")}");
        }

        if (!Application.runInBackground) Application.runInBackground = true;

        ProcessCommands();
        InputInjector.Tick();

        var player = SafePlayer();
        if (player != null)
        {
            TrackDamage();
            RefreshBoss();
            RefreshHits();
            _rings.Refresh();
            _arena.Tick(PlayerHealth(out _), _bossHealth != null);
            EnforceBossFloor();
        }

        ApplyTimeScale();

        if (_server != null && _server.HasClient && player != null && Time.frameCount % _sendEvery == 0)
            _server.Send(BuildState(player));

        if (InputInjector.Diagnostics && Time.unscaledTime >= _nextDiag)
        {
            _nextDiag = Time.unscaledTime + 5f;
            var counts = InputInjector.TakeCallCounts();
            if (counts.Count > 0)
            {
                var sb = new StringBuilder("[BlasBot] Chamadas ao InputManager (5s): ");
                foreach (var kv in counts) sb.Append(kv.Key).Append('=').Append(kv.Value).Append("  ");
                LoggerInstance.Msg(sb.ToString());
            }
        }
    }

    // ------------------------------------------------------------------ comandos

    private void ProcessCommands()
    {
        if (_server == null) return;
        int budget = 64;
        while (budget-- > 0 && _server.Incoming.TryDequeue(out var line))
        {
            try { HandleCommand(line); }
            catch (Exception e) { LoggerInstance.Warning($"[BlasBot] Comando inválido '{line}': {e.Message}"); }
        }
    }

    private void HandleCommand(string line)
    {
        using var doc = JsonDocument.Parse(line);
        var root = doc.RootElement;
        string cmd = root.GetProperty("cmd").GetString();

        switch (cmd)
        {
            case "__connected":
                LoggerInstance.Msg("[BlasBot] Cliente conectado");
                _server.Send(BuildHello());
                break;

            case "__disconnected":
                LoggerInstance.Msg("[BlasBot] Cliente desconectado: soltando botões e voltando à velocidade normal");
                InputInjector.ReleaseAll();
                InputInjector.Enabled = false;
                _desiredTimeScale = 1f;
                // o piso da chefe NÃO sai ao desconectar (uma reconexão rápida já a deixou morrer); só F11
                break;

            case "enable":
                InputInjector.Enabled = root.GetProperty("v").GetBoolean();
                if (!InputInjector.Enabled) InputInjector.ReleaseAll();
                break;

            case "input":
                // {"cmd":"input","hold":["Attack"],"h":-1,"v":0}
                if (root.TryGetProperty("hold", out var hold))
                {
                    var list = new List<string>();
                    foreach (var e in hold.EnumerateArray()) list.Add(e.GetString());
                    InputInjector.SetHeld(list);
                }
                float h = root.TryGetProperty("h", out var hv) ? hv.GetSingle() : 0f;
                float v = root.TryGetProperty("v", out var vv) ? vv.GetSingle() : 0f;
                InputInjector.SetAxes(h, v);
                break;

            case "tap":
                // {"cmd":"tap","button":"Jump","frames":3}
                InputInjector.Tap(root.GetProperty("button").GetString(),
                    root.TryGetProperty("frames", out var fr) ? fr.GetInt32() : 2);
                break;

            case "release":
                InputInjector.ReleaseAll();
                break;

            case "timescale":
                _desiredTimeScale = Mathf.Clamp(root.GetProperty("v").GetSingle(), 0.1f, 10f);
                break;

            case "god":
                _god = root.GetProperty("v").GetBoolean();
                break;

            case "auto":
                // {"cmd":"auto","v":true}: continua o save e vai até a arena sozinho
                _auto.Set(root.GetProperty("v").GetBoolean());
                _arena.AutoMode = _auto.Enabled;
                break;

            case "boss_floor":
                // {"cmd":"boss_floor","v":120}: a chefe nunca fica abaixo disso (0 = desliga)
                _bossFloor = root.GetProperty("v").GetInt32();
                break;

            case "heal":
                // {"cmd":"heal","player":true,"boss":true}
                if (!root.TryGetProperty("player", out var hp) || hp.GetBoolean()) HealPlayer();
                if (!root.TryGetProperty("boss", out var hb) || hb.GetBoolean()) HealBoss();
                break;

            case "autoreturn":
                if (_arena.Enabled != root.GetProperty("v").GetBoolean()) _arena.Toggle();
                break;

            case "send_every":
                _sendEvery = Math.Max(1, root.GetProperty("v").GetInt32());
                break;

            case "set_axis":
                // {"cmd":"set_axis","name":"Engagement","v":7}: índice do eixo do R2 (gancho do chicote)
                InputInjector.SetEngagementAxis(root.GetProperty("v").GetInt32());
                break;

            case "diag":
                InputInjector.Diagnostics = root.GetProperty("v").GetBoolean();
                break;

            default:
                LoggerInstance.Warning($"[BlasBot] Comando desconhecido: {cmd}");
                break;
        }
    }

    // ------------------------------------------------------------------ velocidade

    private void ApplyTimeScale()
    {
        // O jogo muda o timeScale em efeitos de impacto (hitstop) e pausas.
        // Só sobrescrevemos quando ele está no valor "normal", para não quebrar esses efeitos.
        float ts = Time.timeScale;
        if (Mathf.Approximately(_desiredTimeScale, 1f))
        {
            if (ts > 1.01f) Time.timeScale = 1f;
            return;
        }
        if (Mathf.Approximately(ts, 1f) || ts > 1.01f)
            Time.timeScale = _desiredTimeScale;
    }

    // ------------------------------------------------------------------ jogador

    private static GameObject SafePlayer()
    {
        try { return CoreCache.PlayerSpawn?.PlayerInstance; }
        catch { return null; }
    }

    private static int PlayerHealth(out int max)
    {
        max = -1;
        try
        {
            var stats = AssetStorage.PlayerStats;
            var id = AssetStorage.RangeStats["Health"];
            max = stats.GetMaxValue(id);
            return stats.GetCurrentValue(id);
        }
        catch { return -1; }
    }

    /// <summary>Soma o dano levado neste frame (antes de curar, no modo invencível).</summary>
    private void TrackDamage()
    {
        int hp = PlayerHealth(out int max);
        if (hp < 0) return;
        if (_lastHp >= 0 && hp < _lastHp) _dmgTaken += _lastHp - hp;
        if (_god && hp < max) { HealPlayer(); hp = max; }
        _lastHp = hp;
    }

    private static void HealPlayer()
    {
        try
        {
            var stats = AssetStorage.PlayerStats;
            var id = AssetStorage.RangeStats["Health"];
            int max = stats.GetMaxValue(id);
            if (stats.GetCurrentValue(id) < max) stats.SetCurrentValue(id, max);
        }
        catch { }
    }

    // ------------------------------------------------------------------ chefe

    private void RefreshBoss()
    {
        bool lost = _bossGo == null || _bossHealth == null;
        if (!lost && Time.unscaledTime < _nextBossSearch) return;
        _nextBossSearch = Time.unscaledTime + (lost ? 0.5f : 3f);

        try
        {
            HealthComponent best = null; string bestName = "";
            foreach (var src in UnityEngine.Object.FindObjectsOfType<LifebarDataSource>())
            {
                if (src == null || src.bossLocalizedData == null) continue;
                var hc = src.health;
                if (hc == null || !hc.gameObject.activeInHierarchy) continue;
                best = hc; bestName = src.bossLocalizedData.name;
                if (hc.IsAlive()) break;
            }

            if (best == null) { _bossHealth = null; _bossGo = null; _bossName = ""; return; }
            // Mesmo chefe: só procura de novo os animators se ainda não achou nenhum
            if (best == _bossHealth && _bossAnimators.Length > 0) return;
            bool same = best == _bossHealth;

            _bossHealth = best;
            _bossGo = best.gameObject;
            _bossName = bestName;
            _bossAnimators = FindBossAnimators(_bossGo, SafePlayer());
            if (!same || _bossAnimators.Length > 0)
                LoggerInstance.Msg($"[BlasBot] Chefe detectado: {_bossName} ({_bossGo.name}), {_bossAnimators.Length} animators: " +
                                   string.Join(", ", _bossAnimators.Select(a => a.gameObject.name)));
        }
        catch (Exception e)
        {
            LoggerInstance.Warning($"[BlasBot] Erro procurando chefe: {e.Message}");
            _bossHealth = null; _bossGo = null;
        }
    }

    /// <summary>
    /// A vida do chefe fica num objeto filho (ex.: "character_killable"), e os Animators
    /// costumam estar no pai ou em irmãos. Sobe até 4 níveis procurando, sem chegar à raiz
    /// da cena e ignorando o que for do Penitente.
    /// </summary>
    private static Animator[] FindBossAnimators(GameObject boss, GameObject player)
    {
        var t = boss.transform;
        for (int level = 0; level < 5 && t != null; level++)
        {
            var found = t.GetComponentsInChildren<Animator>(false)
                .Where(a => a != null && a.runtimeAnimatorController != null
                            && (player == null || !a.transform.IsChildOf(player.transform)))
                .Take(8).ToArray();
            if (found.Length > 0) return found;
            if (t.parent == null || t.parent.parent == null) break;   // não sobe até a raiz da cena
            t = t.parent;
        }
        return Array.Empty<Animator>();
    }

    private void EnforceBossFloor()
    {
        if (_bossFloor <= 0 || _bossHealth == null) return;
        try
        {
            int hp = _bossHealth.GetCurrentHealth();
            if (hp > 0 && hp < _bossFloor) _bossHealth.SetCurrentHealth(_bossFloor);
        }
        catch { }
    }

    private void HealBoss()
    {
        try { if (_bossHealth != null) _bossHealth.SetCurrentHealth(_bossHealth.GetMaxHealth()); }
        catch { }
    }

    // ------------------------------------------------------------------ perigos

    private void RefreshHits()
    {
        // Projéteis aparecem e somem o tempo todo, então reprocuramos com frequência
        if (Time.unscaledTime < _nextHitSearch) return;
        _nextHitSearch = Time.unscaledTime + 0.1f;
        try { _attackHits = UnityEngine.Object.FindObjectsOfType<AttackHit>().ToArray(); }
        catch { _attackHits = Array.Empty<AttackHit>(); }
    }

    // ------------------------------------------------------------------ JSON

    private string BuildHello()
    {
        var sb = new StringBuilder();
        var inputs = InputInjector.ListInputs();
        LoggerInstance.Msg($"[BlasBot] InputData carregados ({inputs.Count}): {string.Join(", ", inputs)}");
        sb.Append("{\"type\":\"hello\",\"version\":\"0.2.0\",\"inputs\":[");
        for (int i = 0; i < inputs.Count; i++)
        {
            if (i > 0) sb.Append(',');
            Str(sb, inputs[i]);
        }
        sb.Append("]}");
        return sb.ToString();
    }

    private string BuildState(GameObject player)
    {
        var sb = new StringBuilder(1024);
        sb.Append("{\"type\":\"state\"");
        sb.Append(",\"frame\":").Append(Time.frameCount);
        sb.Append(",\"t\":"); F(sb, Time.time);
        sb.Append(",\"ut\":"); F(sb, Time.unscaledTime);
        sb.Append(",\"ts\":"); F(sb, Time.timeScale);
        sb.Append(",\"bot\":").Append(InputInjector.Enabled ? "true" : "false");
        sb.Append(",\"held\":[").Append(InputInjector.HeldSummary()).Append(']');
        sb.Append(",\"arena\":"); Str(sb, _arena.ArenaRoom);

        // Jogador
        Vector2 pp = player.transform.position;
        Vector2 vel = Time.deltaTime > 0 ? (pp - _lastPlayerPos) / Time.deltaTime : Vector2.zero;
        _lastPlayerPos = pp;
        int php = PlayerHealth(out int pmax);
        if (_lastPlayer != player) { _lastPlayer = player; _playerAnimator = FindMainAnimator(player); }
        sb.Append(",\"player\":{\"x\":"); F(sb, pp.x); sb.Append(",\"y\":"); F(sb, pp.y);
        sb.Append(",\"vx\":"); F(sb, vel.x); sb.Append(",\"vy\":"); F(sb, vel.y);
        sb.Append(",\"face\":"); F(sb, Mathf.Sign(player.transform.lossyScale.x));
        sb.Append(",\"hp\":").Append(php).Append(",\"maxhp\":").Append(pmax);
        sb.Append(",\"dmg\":").Append(_dmgTaken);
        sb.Append(",\"ring\":").Append(_rings.OnRing(player) ? "true" : "false");
        sb.Append(",\"anim\":"); AnimJson(sb, _playerAnimator);
        sb.Append('}');

        // Chefe
        sb.Append(",\"boss\":");
        if (_bossGo != null && _bossHealth != null)
        {
            Vector2 bp = _bossGo.transform.position;
            sb.Append("{\"name\":"); Str(sb, _bossName);
            sb.Append(",\"x\":"); F(sb, bp.x); sb.Append(",\"y\":"); F(sb, bp.y);
            sb.Append(",\"face\":"); F(sb, Mathf.Sign(_bossGo.transform.lossyScale.x));
            int bhp = -1, bmax = -1;
            try { bhp = _bossHealth.GetCurrentHealth(); bmax = _bossHealth.GetMaxHealth(); } catch { }
            sb.Append(",\"hp\":").Append(bhp).Append(",\"maxhp\":").Append(bmax);
            sb.Append(",\"anims\":[");
            bool first = true;
            foreach (var a in _bossAnimators)
            {
                if (a == null || !a.isActiveAndEnabled || a.runtimeAnimatorController == null) continue;
                if (!first) sb.Append(',');
                first = false;
                AnimJson(sb, a, includeObject: true);
            }
            sb.Append("]}");
        }
        else sb.Append("null");

        // Perigos ativos (hitboxes de ataque que não são do jogador)
        _rings.AppendJson(sb, pp);
        sb.Append(",\"hazards\":[");
        bool firstHit = true;
        foreach (var hit in _attackHits)
        {
            try
            {
                if (hit == null || !hit.isActiveAndEnabled || !hit.IsHitboxActive()) continue;
                if (hit.transform.IsChildOf(player.transform)) continue;
                var col = hit.GetHitbox();
                if (col == null || !col.enabled) continue;
                var b = col.bounds;
                if (Mathf.Abs(b.center.x - pp.x) > 30f || Mathf.Abs(b.center.y - pp.y) > 20f) continue;

                if (!firstHit) sb.Append(',');
                firstHit = false;
                sb.Append("{\"name\":"); Str(sb, hit.gameObject.name);
                sb.Append(",\"x\":"); F(sb, b.center.x); sb.Append(",\"y\":"); F(sb, b.center.y);
                sb.Append(",\"w\":"); F(sb, b.size.x); sb.Append(",\"h\":"); F(sb, b.size.y);
                sb.Append(",\"parry\":").Append(hit.CanBeParried() ? "true" : "false");
                sb.Append(",\"unblock\":").Append(hit.IsUnblockable() ? "true" : "false");
                sb.Append('}');
            }
            catch { }
        }
        sb.Append("]}");
        return sb.ToString();
    }

    private static Animator FindMainAnimator(GameObject go)
    {
        try
        {
            Animator best = null;
            foreach (var a in go.GetComponentsInChildren<Animator>(false))
            {
                if (a.runtimeAnimatorController == null) continue;
                if (best == null) best = a;
            }
            return best;
        }
        catch { return null; }
    }

    private static void AnimJson(StringBuilder sb, Animator a, bool includeObject = false)
    {
        if (a == null) { sb.Append("null"); return; }
        try
        {
            var info = a.GetCurrentAnimatorStateInfo(0);
            string clip = "";
            var clips = a.GetCurrentAnimatorClipInfo(0);
            if (clips != null && clips.Length > 0 && clips[0].clip != null) clip = clips[0].clip.name;

            sb.Append('{');
            if (includeObject) { sb.Append("\"obj\":"); Str(sb, a.gameObject.name); sb.Append(','); }
            sb.Append("\"clip\":"); Str(sb, clip);
            sb.Append(",\"hash\":").Append(info.shortNameHash);
            sb.Append(",\"nt\":"); F(sb, info.normalizedTime);
            sb.Append(",\"len\":"); F(sb, info.length);
            sb.Append(",\"trans\":").Append(a.IsInTransition(0) ? "true" : "false");
            sb.Append('}');
        }
        catch { sb.Append("null"); }
    }

    private static void F(StringBuilder sb, float v)
    {
        if (float.IsNaN(v) || float.IsInfinity(v)) v = 0;
        sb.Append(v.ToString("0.###", Inv));
    }

    private static void Str(StringBuilder sb, string s)
    {
        sb.Append('"');
        foreach (char c in s ?? "")
        {
            switch (c)
            {
                case '"': sb.Append("\\\""); break;
                case '\\': sb.Append("\\\\"); break;
                case '\n': sb.Append("\\n"); break;
                case '\r': break;
                default:
                    if (c < 0x20) sb.Append(' ');
                    else sb.Append(c);
                    break;
            }
        }
        sb.Append('"');
    }
}

using Il2CppTGK.Game;
using Il2CppTGK.Game.PlayerSpawn;
using MelonLoader;
using System;
using System.IO;
using UnityEngine;

namespace BlasBot;

/// <summary>
/// Volta sozinho para a arena do chefe quando o Penitente morre lá e renasce em outro lugar.
///
/// Importante: ler o RoomManager no menu/carregando derruba o jogo (crash nativo que o
/// try/catch não pega). Por isso só consultamos a sala em dois momentos estáveis:
///   1. quando o chefe aparece (registra a arena e a porta de entrada);
///   2. alguns segundos depois de renascer de uma morte na arena.
/// F7 liga/desliga.
/// </summary>
internal sealed class ArenaReturn
{
    private readonly MelonLogger.Instance _log;
    private readonly string _file;

    public bool Enabled = true;
    /// <summary>Modo automático: em jogo, fora da arena e sem chefe por alguns segundos -> teleporta.</summary>
    public bool AutoMode;
    private float _noBossSince = -1f;
    private float _nextAutoTry;
    private int _autoTries;
    public string ArenaRoom { get; private set; } = "";
    private int _arenaEntry = -1;

    private bool _bossWasPresent;
    private bool _diedInArena;
    private float _aliveSince = -1f;
    private float _nextTry;
    private int _tries;
    private float _quietUntil;

    public ArenaReturn(MelonLogger.Instance log)
    {
        _log = log;
        _file = Path.Combine(Environment.CurrentDirectory, "Modding", "config", "BlasBot_arena.txt");
        try
        {
            if (File.Exists(_file))
            {
                var parts = File.ReadAllText(_file).Trim().Split('|');
                ArenaRoom = parts[0];
                _arenaEntry = parts.Length > 1 && int.TryParse(parts[1], out var e) ? e : -1;
                _log.Msg($"[BlasBot] Arena salva: {ArenaRoom} (porta {_arenaEntry})");
            }
        }
        catch (Exception ex) { _log.Warning($"[BlasBot] Não li {_file}: {ex.Message}"); }
    }

    public void Toggle()
    {
        Enabled = !Enabled;
        _log.Msg($"[BlasBot] Voltar para a arena ao renascer: {(Enabled ? "LIGADO" : "desligado")}" +
                 (ArenaRoom == "" ? " (arena ainda não conhecida: entre na sala do chefe uma vez)" : $" ({ArenaRoom})"));
    }

    /// <summary>Depois de carregar uma cena, não mexe em nada por alguns segundos.</summary>
    public void SceneLoaded() => _quietUntil = Time.unscaledTime + 5f;

    /// <summary>Lê a sala atual. Só chamar com o Penitente em jogo e fora de carregamento.</summary>
    private static string CurrentRoomName()
    {
        try
        {
            var rm = CoreCache.Room;
            if (rm == null || rm.InsideChangeProcess) return null;
            return rm.CurrentRoom?.Name;
        }
        catch { return null; }
    }

    /// <summary>Chamado a cada frame com o Penitente em jogo. Normalmente não toca no jogo.</summary>
    public void Tick(int playerHp, bool bossPresent)
    {
        if (Time.unscaledTime < _quietUntil) return;

        // 1) Chefe acabou de aparecer: esta sala é a arena
        if (bossPresent && !_bossWasPresent)
        {
            var room = CurrentRoomName();
            if (!string.IsNullOrEmpty(room) && room != ArenaRoom)
            {
                ArenaRoom = room;
                try { _arenaEntry = CoreCache.PlayerSpawn.SpawnEntryId; } catch { _arenaEntry = -1; }
                _log.Msg($"[BlasBot] Arena registrada: {ArenaRoom} (porta {_arenaEntry})");
                try
                {
                    Directory.CreateDirectory(Path.GetDirectoryName(_file));
                    File.WriteAllText(_file, $"{ArenaRoom}|{_arenaEntry}");
                }
                catch { }
            }
        }

        // 2) Morreu durante a luta (vida 0 com o chefe presente)
        if (playerHp == 0 && (bossPresent || _bossWasPresent) && ArenaRoom != "" && !_diedInArena)
        {
            _log.Msg("[BlasBot] Penitente morreu na arena");
            _diedInArena = true;
            _aliveSince = -1f;
            _tries = 0;
        }
        _bossWasPresent = bossPresent;

        // 4) Modo automático: acabou de carregar o save (ou está fora da arena) -> vai para a arena
        if (AutoMode && !_diedInArena && ArenaRoom != "" && playerHp > 0)
        {
            if (bossPresent) { _noBossSince = -1f; _autoTries = 0; }
            else
            {
                if (_noBossSince < 0) _noBossSince = Time.unscaledTime;
                if (Time.unscaledTime - _noBossSince > 6f && Time.unscaledTime >= _nextAutoTry)
                {
                    _nextAutoTry = Time.unscaledTime + (_autoTries < 3 ? 15f : 120f);
                    var where = CurrentRoomName();
                    if (where != null && where != ArenaRoom)
                    {
                        _autoTries++;
                        try
                        {
                            _log.Msg($"[BlasBot] Modo automático: em {where}, teleportando para a arena {ArenaRoom} (porta {_arenaEntry})");
                            CoreCache.PlayerSpawn.TeleportPlayer(new SceneEntryID { scene = ArenaRoom, entryId = _arenaEntry }, false, null);
                        }
                        catch (Exception e) { _log.Warning($"[BlasBot] Teleporte falhou: {e.Message}"); }
                    }
                }
            }
        }

        if (!Enabled || !_diedInArena || playerHp <= 0) return;
        if (_aliveSince < 0) _aliveSince = Time.unscaledTime;

        // 3) Renasceu: espera a animação e confere onde está
        if (Time.unscaledTime - _aliveSince < 3f || Time.unscaledTime < _nextTry) return;
        _nextTry = Time.unscaledTime + 6f;

        var now = CurrentRoomName();
        if (now == null) return;                         // trocando de sala: tenta depois
        if (now == ArenaRoom)
        {
            if (_tries > 0) _log.Msg("[BlasBot] De volta à arena");
            _diedInArena = false;
            return;
        }
        if (_tries >= 3)
        {
            _log.Warning("[BlasBot] Não consegui voltar para a arena depois de 3 tentativas; desisti.");
            _diedInArena = false;
            return;
        }
        _tries++;
        try
        {
            _log.Msg($"[BlasBot] Renasceu em {now}: teleportando para a arena {ArenaRoom} (porta {_arenaEntry})");
            CoreCache.PlayerSpawn.TeleportPlayer(new SceneEntryID { scene = ArenaRoom, entryId = _arenaEntry }, false, null);
        }
        catch (Exception e)
        {
            _log.Warning($"[BlasBot] Teleporte falhou: {e.Message}");
        }
    }
}

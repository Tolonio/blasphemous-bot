using Il2CppTGK.Game.Components.UI;
using MelonLoader;
using System;
using UnityEngine;

namespace BlasBot;

/// <summary>
/// Modo automático: no menu principal, aperta "Continuar" sozinho (MainMenuWindowLogic.TryContinueLastSave).
/// Liga com o arquivo Modding/config/BlasBot_auto.txt (o treino_noturno.sh cria) ou com o comando "auto".
/// F6 liga/desliga.
/// </summary>
internal sealed class AutoStart
{
    private readonly MelonLogger.Instance _log;
    public readonly string File = System.IO.Path.Combine(Environment.CurrentDirectory, "Modding", "config", "BlasBot_auto.txt");
    public bool Enabled;
    private bool _inMenu;
    private bool _sawScene;          // já carregou alguma cena (menu ou jogo)?
    private float _bootTime = -1f;
    private float _nextPress;
    private float _menuSince;
    private float _nextTry;
    private int _tries;

    public AutoStart(MelonLogger.Instance log)
    {
        _log = log;
        try { Enabled = System.IO.File.Exists(File); } catch { }
        if (Enabled) _log.Msg("[BlasBot] Modo automático LIGADO (BlasBot_auto.txt): continua o save e vai até a arena sozinho");
    }

    public void Set(bool on)
    {
        Enabled = on;
        try
        {
            if (on) System.IO.File.WriteAllText(File, "ligado\n");
            else if (System.IO.File.Exists(File)) System.IO.File.Delete(File);
        }
        catch { }
        _log.Msg($"[BlasBot] Modo automático: {(on ? "LIGADO" : "desligado")}");
    }

    public void SceneLoaded(string sceneName)
    {
        if (sceneName != null && (sceneName.IndexOf("MainMenu", StringComparison.OrdinalIgnoreCase) >= 0
                                  || (sceneName.Length > 1 && sceneName[0] == 'Z' && char.IsDigit(sceneName[1]))))
            _sawScene = true;
        _log.Msg($"[BlasBot] Cena carregada: {sceneName}");
        _inMenu = sceneName != null && sceneName.IndexOf("MainMenu", StringComparison.OrdinalIgnoreCase) >= 0;
        _menuSince = Time.unscaledTime;
        _tries = 0;
    }

    /// <summary>Aperta "Confirmar" (mesmo bit do pulo) por 3 quadros.</summary>
    private void PressConfirm(string why)
    {
        InputInjector.Enabled = true;
        InputInjector.Tap("Jump", 3);
        _log.Msg($"[BlasBot] Modo automático: apertando Confirmar ({why})");
    }

    public void Tick()
    {
        if (!Enabled) return;
        if (_bootTime < 0) _bootTime = Time.unscaledTime;
        // Tela de título ("aperte um botão"): nenhuma cena carregada ainda -> aperta Confirmar a cada 3 s
        if (!_sawScene)
        {
            if (Time.unscaledTime - _bootTime > 12f && Time.unscaledTime >= _nextPress)
            {
                _nextPress = Time.unscaledTime + 3f;
                PressConfirm("tela de título");
            }
            return;
        }
        if (!_inMenu) return;
        // espera o menu assentar; tenta a cada 3 s, no máximo 10 vezes por visita ao menu
        if (Time.unscaledTime - _menuSince < 5f || Time.unscaledTime < _nextTry || _tries >= 10) return;
        _nextTry = Time.unscaledTime + 3f;
        _tries++;
        try
        {
            var menu = UnityEngine.Object.FindObjectOfType<MainMenuWindowLogic>();
            if (menu == null) { PressConfirm($"menu ainda não pronto, tentativa {_tries}"); return; }
            if (!menu.hasInitialisedSlots) { _log.Msg($"[BlasBot] Modo automático: slots ainda carregando (tentativa {_tries})"); return; }
            bool ok = menu.TryContinueLastSave();
            _log.Msg($"[BlasBot] Modo automático: Continuar o último save -> {(ok ? "carregando" : "não deu")}");
            if (ok) _inMenu = false;
        }
        catch (Exception e)
        {
            _log.Warning($"[BlasBot] Modo automático: erro no menu: {e.Message}");
        }
    }
}

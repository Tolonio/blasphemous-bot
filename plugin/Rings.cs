using Il2CppGame._3rd_party.Kinematic2D.Implementation.Scripts.Character_Abilities.Movement;
using Il2CppGame.Components.Geo;
using System;
using System.Globalization;
using System.Text;
using UnityEngine;

namespace BlasBot;

/// <summary>
/// Argolas mágicas (MagicRingClimbPoint) que aparecem na luta, por exemplo quando o chão pega fogo.
/// O Penitente se agarra sozinho ao encostar numa delas (habilidade MagicRingClimb; não há botão
/// de agarrar: pulo salta/solta, baixo solta). Mandamos ao cliente a posição de cada argola e se
/// o Penitente está pendurado.
/// </summary>
internal sealed class Rings
{
    private static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

    private MagicRingClimbPoint[] _rings = Array.Empty<MagicRingClimbPoint>();
    private float _nextSearch;
    private MagicRingClimb _climb;
    private GameObject _climbOwner;

    public void SceneLoaded()
    {
        _rings = Array.Empty<MagicRingClimbPoint>();
        _climb = null; _climbOwner = null;
        _nextSearch = 0;
    }

    public void Refresh()
    {
        // As argolas aparecem e somem durante a luta: procura de novo 4x por segundo
        if (Time.unscaledTime < _nextSearch) return;
        _nextSearch = Time.unscaledTime + 0.25f;
        try { _rings = UnityEngine.Object.FindObjectsOfType<MagicRingClimbPoint>(); }
        catch { _rings = Array.Empty<MagicRingClimbPoint>(); }
    }

    /// <summary>true se o Penitente está pendurado numa argola.</summary>
    public bool OnRing(GameObject player)
    {
        try
        {
            if (player != _climbOwner)
            {
                _climbOwner = player;
                _climb = player.GetComponentInChildren<MagicRingClimb>(true);
            }
            return _climb != null && _climb.climbPointGrabbed;
        }
        catch { return false; }
    }

    /// <summary>"rings":[[x,y,raio,pegável(1/0)],...] só das argolas ativas na cena.</summary>
    public void AppendJson(StringBuilder sb, Vector2 playerPos)
    {
        sb.Append(",\"rings\":[");
        bool first = true;
        foreach (var r in _rings)
        {
            try
            {
                if (r == null || !r.gameObject.activeInHierarchy) continue;
                Vector2 p = r.transform.position;
                if (Mathf.Abs(p.x - playerPos.x) > 30f || Mathf.Abs(p.y - playerPos.y) > 20f) continue;
                var col = r.circleCollider2D;
                bool grabbable = col != null && col.enabled && col.gameObject.activeInHierarchy;
                float radius = col != null ? col.radius * Mathf.Abs(r.transform.lossyScale.x) : 0f;
                if (!first) sb.Append(',');
                first = false;
                sb.Append('[').Append(p.x.ToString("0.###", Inv)).Append(',')
                  .Append(p.y.ToString("0.###", Inv)).Append(',')
                  .Append(radius.ToString("0.###", Inv)).Append(',')
                  .Append(grabbable ? '1' : '0').Append(']');
            }
            catch { }
        }
        sb.Append(']');
    }
}

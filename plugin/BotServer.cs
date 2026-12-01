using System;
using System.Collections.Concurrent;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;

namespace BlasBot;

/// <summary>
/// Servidor TCP local (127.0.0.1) com um cliente por vez.
/// Protocolo: uma mensagem JSON por linha, nos dois sentidos.
/// Toda a rede roda em threads de fundo; o jogo só lê/escreve nas filas.
/// </summary>
internal sealed class BotServer : IDisposable
{
    private readonly int _port;
    private TcpListener _listener;
    private Thread _acceptThread;
    private volatile bool _running;

    private TcpClient _client;
    private StreamWriter _writer;
    private readonly object _clientLock = new();

    // Comandos recebidos (thread de rede -> thread do jogo)
    public readonly ConcurrentQueue<string> Incoming = new();

    // Estados a enviar (thread do jogo -> thread de rede). Limitada: se o cliente
    // estiver lento, descartamos estados antigos em vez de travar o jogo.
    private readonly BlockingCollection<string> _outgoing = new(boundedCapacity: 256);
    private Thread _sendThread;

    public bool HasClient
    {
        get { lock (_clientLock) return _client != null && _client.Connected; }
    }

    public BotServer(int port) => _port = port;

    public void Start()
    {
        _running = true;
        _listener = new TcpListener(IPAddress.Loopback, _port);
        _listener.Start();

        _acceptThread = new Thread(AcceptLoop) { IsBackground = true, Name = "BlasBot-accept" };
        _acceptThread.Start();

        _sendThread = new Thread(SendLoop) { IsBackground = true, Name = "BlasBot-send" };
        _sendThread.Start();
    }

    public void Send(string line)
    {
        if (!HasClient) return;
        if (!_outgoing.TryAdd(line))
        {
            // Fila cheia: joga fora o mais antigo e tenta de novo
            _outgoing.TryTake(out _);
            _outgoing.TryAdd(line);
        }
    }

    private void AcceptLoop()
    {
        while (_running)
        {
            TcpClient client;
            try { client = _listener.AcceptTcpClient(); }
            catch { if (!_running) return; continue; }

            client.NoDelay = true;
            lock (_clientLock)
            {
                try { _client?.Close(); } catch { }
                _client = client;
                _writer = new StreamWriter(client.GetStream(), new UTF8Encoding(false)) { AutoFlush = false, NewLine = "\n" };
            }
            while (_outgoing.TryTake(out _)) { }
            Incoming.Enqueue("{\"cmd\":\"__connected\"}");

            var readThread = new Thread(() => ReadLoop(client)) { IsBackground = true, Name = "BlasBot-read" };
            readThread.Start();
        }
    }

    private void ReadLoop(TcpClient client)
    {
        try
        {
            using var reader = new StreamReader(client.GetStream(), Encoding.UTF8);
            string line;
            while (_running && (line = reader.ReadLine()) != null)
            {
                if (line.Length > 0) Incoming.Enqueue(line);
            }
        }
        catch { }
        finally
        {
            lock (_clientLock)
            {
                if (_client == client) { _client = null; _writer = null; }
            }
            try { client.Close(); } catch { }
            Incoming.Enqueue("{\"cmd\":\"__disconnected\"}");
        }
    }

    private void SendLoop()
    {
        while (_running)
        {
            string line;
            try { line = _outgoing.Take(); }
            catch { return; }

            StreamWriter w;
            lock (_clientLock) w = _writer;
            if (w == null) continue;
            try
            {
                w.WriteLine(line);
                // Junta o que mais estiver na fila antes de dar flush
                while (_outgoing.TryTake(out var more)) w.WriteLine(more);
                w.Flush();
            }
            catch { }
        }
    }

    public void Dispose()
    {
        _running = false;
        try { _listener?.Stop(); } catch { }
        lock (_clientLock) { try { _client?.Close(); } catch { } }
        _outgoing.CompleteAdding();
    }
}

using System;
using System.Collections.Concurrent;
using System.IO;
using System.IO.Pipes;
using System.Text;
using System.Threading;

namespace Narrator.Subtitles
{
    internal sealed class PipeSender : IDisposable
    {
        // Must match shared/constants.py: \\.\pipe\narrator-engine-{game_id}.
        // NamedPipeClientStream takes only the final name, without the Windows prefix.
        private const string PipePrefix = "narrator-engine-";
        private const int Capacity = 256, MaxIdBytes = 1024;
        private const int ConnectTimeoutMs = 100, WriteTimeoutMs = 200, JoinTimeoutMs = 2000;
        private static readonly Encoding Utf8 = new UTF8Encoding(false, true);
        private readonly BlockingCollection<string> queue = new BlockingCollection<string>(Capacity);
        private readonly Thread worker;
        private readonly string name;
        private int disposed;

        internal PipeSender(string gameId)
        {
            if (gameId.Length == 0 || gameId.Length >= 512) throw new ArgumentException("Invalid GameId");
            foreach (char c in gameId)
                if (!(c >= 'a' && c <= 'z') && !(c >= 'A' && c <= 'Z') &&
                    !(c >= '0' && c <= '9') && c != '_' && c != '-')
                    throw new ArgumentException("Invalid GameId");
            name = PipePrefix + gameId;
            worker = new Thread(Run) { IsBackground = true, Name = "Narrator pipe sender" };
            worker.Start();
        }

        internal void TrySend(string eventId)
        {
            if (Volatile.Read(ref disposed) != 0 || string.IsNullOrEmpty(eventId)) return;
            try
            {
                if (Utf8.GetByteCount(eventId) >= MaxIdBytes) return;
                queue.TryAdd(eventId); // Never wait inside a subtitle callback.
            }
            catch (InvalidOperationException) { } // Concurrent shutdown.
            catch (EncoderFallbackException) { } // Invalid UTF-16 input.
        }

        internal static string JsonLine(string value)
        {
            var result = new StringBuilder("{\"event_id\": \"");
            foreach (char c in value)
            {
                if (c == '"' || c == '\\') result.Append('\\').Append(c);
                else if (c < ' ') result.Append("\\u").Append(((int)c).ToString("x4"));
                else result.Append(c);
            }
            return result.Append("\"}\n").ToString();
        }

        private void Run()
        {
            NamedPipeClientStream? pipe = null;
            try
            {
                foreach (string id in queue.GetConsumingEnumerable())
                {
                    if (Volatile.Read(ref disposed) != 0) break;
                    try
                    {
                        if (pipe == null)
                        {
                            pipe = new NamedPipeClientStream(".", name, PipeDirection.Out, PipeOptions.Asynchronous);
                            pipe.Connect(ConnectTimeoutMs);
                        }
                        byte[] bytes = Utf8.GetBytes(JsonLine(id));
                        var write = pipe.WriteAsync(bytes, 0, bytes.Length);
                        if (!write.Wait(WriteTimeoutMs))
                        {
                            // Disposing cancels the pending OS operation. Observe eventual faults.
                            pipe.Dispose();
                            pipe = null;
                            _ = write.ContinueWith(task => { _ = task.Exception; },
                                System.Threading.Tasks.TaskContinuationOptions.OnlyOnFaulted);
                        }
                    }
                    catch (Exception error) when (error is IOException || error is TimeoutException ||
                        error is UnauthorizedAccessException || error is AggregateException)
                    {
                        pipe?.Dispose();
                        pipe = null; // Drop this event; reconnect on the next, never replay old dialogue.
                    }
                }
            }
            finally { pipe?.Dispose(); }
        }

        public void Dispose()
        {
            if (Interlocked.Exchange(ref disposed, 1) != 0) return;
            queue.CompleteAdding();
            // Do not dispose a collection that a timed-out background thread may still use.
            worker.Join(JoinTimeoutMs);
            // A callback that raced with disposal may still hold this collection.
            // Leave its managed cleanup to GC instead of disposing beneath that callback.
        }
    }
}

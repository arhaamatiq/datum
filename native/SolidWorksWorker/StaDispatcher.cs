using System.Collections.Concurrent;

namespace Datum.SolidWorksWorker;

/// <summary>
/// Serializes all SOLIDWORKS COM calls onto a single dedicated STA thread.
/// SOLIDWORKS COM objects require STA apartment affinity; executing COM calls from
/// ASP.NET Core MTA thread-pool threads causes RPC_E_WRONG_THREAD or rebuild hangs.
/// </summary>
public sealed class StaDispatcher : IDisposable
{
    private readonly BlockingCollection<Action> _queue = new();
    private readonly Thread _thread;

    public StaDispatcher()
    {
        _thread = new Thread(RunLoop)
        {
            Name = "SolidWorks-STA",
            IsBackground = true
        };
        if (OperatingSystem.IsWindows())
        {
            _thread.SetApartmentState(ApartmentState.STA);
        }
        _thread.Start();
    }

    public int ThreadId => _thread.ManagedThreadId;

    public Task<T> InvokeAsync<T>(Func<T> work, CancellationToken ct = default)
    {
        var tcs = new TaskCompletionSource<T>(TaskCreationOptions.RunContinuationsAsynchronously);
        _queue.Add(() =>
        {
            if (ct.IsCancellationRequested)
            {
                tcs.TrySetCanceled(ct);
                return;
            }
            try
            {
                tcs.TrySetResult(work());
            }
            catch (Exception ex)
            {
                tcs.TrySetException(ex);
            }
        }, ct);
        return tcs.Task;
    }

    private void RunLoop()
    {
        foreach (var action in _queue.GetConsumingEnumerable())
        {
            action();
        }
    }

    public void Dispose()
    {
        _queue.CompleteAdding();
        if (_thread.IsAlive)
        {
            _thread.Join(TimeSpan.FromSeconds(5));
        }
        _queue.Dispose();
    }
}

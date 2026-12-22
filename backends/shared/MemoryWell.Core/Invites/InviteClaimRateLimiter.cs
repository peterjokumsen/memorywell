namespace MemoryWell.Core.Invites;

/// <summary>
/// Fixed-size sliding-window limiter for invite claim attempts, keyed by
/// authenticated principal id. It protects against token guessing without
/// storing or logging token values.
/// </summary>
public sealed class InviteClaimRateLimiter
{
    public const int DefaultMaxAttempts = 10;
    public static readonly TimeSpan DefaultWindow = TimeSpan.FromMinutes(1);

    private readonly int _maxAttempts;
    private readonly TimeSpan _window;
    private readonly TimeProvider _timeProvider;
    private readonly Lock _gate = new();
    private readonly Dictionary<string, Queue<DateTimeOffset>> _attempts = new(StringComparer.Ordinal);

    public InviteClaimRateLimiter()
        : this(DefaultMaxAttempts, DefaultWindow, TimeProvider.System)
    {
    }

    public InviteClaimRateLimiter(
        int maxAttempts,
        TimeSpan window,
        TimeProvider? timeProvider = null)
    {
        if (maxAttempts <= 0)
            throw new ArgumentOutOfRangeException(nameof(maxAttempts));
        if (window <= TimeSpan.Zero)
            throw new ArgumentOutOfRangeException(nameof(window));
        _maxAttempts = maxAttempts;
        _window = window;
        _timeProvider = timeProvider ?? TimeProvider.System;
    }

    public bool TryAcquire(string key, out TimeSpan retryAfter)
    {
        var now = _timeProvider.GetUtcNow();
        lock (_gate)
        {
            if (!_attempts.TryGetValue(key, out var queue))
                _attempts[key] = queue = new Queue<DateTimeOffset>();

            var cutoff = now - _window;
            while (queue.Count > 0 && queue.Peek() <= cutoff)
                queue.Dequeue();

            if (queue.Count >= _maxAttempts)
            {
                retryAfter = queue.Peek() + _window - now;
                if (retryAfter <= TimeSpan.Zero)
                    retryAfter = TimeSpan.FromSeconds(1);
                return false;
            }

            queue.Enqueue(now);
            retryAfter = TimeSpan.Zero;
            return true;
        }
    }
}

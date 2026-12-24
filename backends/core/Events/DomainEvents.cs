using Microsoft.Extensions.Logging;

namespace MemoryWell.Core.Events;

public sealed record DomainEvent(
    string EventType,
    string Subject,
    IReadOnlyDictionary<string, object?> Data,
    string? Id = null,
    DateTimeOffset? Time = null
)
{
    public string ResolveId() => Id ?? Guid.NewGuid().ToString();

    public DateTimeOffset ResolveTime() => Time ?? DateTimeOffset.UtcNow;
}

public interface IEventPublisher
{
    Task PublishAsync(DomainEvent domainEvent, CancellationToken cancellationToken = default);
}

public sealed class NullEventPublisher(ILogger<NullEventPublisher>? logger = null) : IEventPublisher
{
    public Task PublishAsync(DomainEvent domainEvent, CancellationToken cancellationToken = default)
    {
        if (logger?.IsEnabled(LogLevel.Warning) == true)
        {
            logger.LogWarning(
                "Event Grid publisher is not configured; dropping domain event type={EventType} subject={Subject}",
                domainEvent.EventType,
                domainEvent.Subject
            );
        }

        return Task.CompletedTask;
    }
}

/// <summary>
/// Test-friendly publisher that records events in order. It is also useful in
/// local development where Event Grid is not provisioned.
/// </summary>
public sealed class RecordingEventPublisher : IEventPublisher
{
    private readonly Lock _gate = new();
    private readonly List<DomainEvent> _events = [];

    public IReadOnlyList<DomainEvent> Events
    {
        get
        {
            lock (_gate)
            {
                return _events.ToArray();
            }
        }
    }

    public Task PublishAsync(DomainEvent domainEvent, CancellationToken cancellationToken = default)
    {
        lock (_gate)
        {
            _events.Add(domainEvent);
        }

        return Task.CompletedTask;
    }
}

using Azure.Core;
using Azure.Identity;
using Azure.Messaging.EventGrid;
using Microsoft.Extensions.Configuration;

namespace MemoryWell.Core.Events;

/// <summary>
/// Publishes domain events to the provisioned Event Grid domain using a
/// managed identity (never a key). The dotted event type maps to a
/// hyphenated Event Grid domain topic name.
/// </summary>
public sealed class EventGridEventPublisher : IEventPublisher, IDisposable
{
    public const string DataVersion = "1.0";

    public static readonly IReadOnlySet<string> ActiveEventTypes = new HashSet<string>(
        StringComparer.Ordinal
    )
    {
        "checkin.due",
        "voice.received",
        "memory.recorded",
        "memory.flagged",
        "alias.requested",
        "alias.updated",
        "invite.claimed",
    };

    private readonly EventGridPublisherClient? _client;

    public EventGridEventPublisher(IConfiguration configuration)
        : this(configuration, client: null) { }

    public EventGridEventPublisher(IConfiguration configuration, EventGridPublisherClient? client)
    {
        if (client is not null)
        {
            _client = client;
            return;
        }

        var endpoint = Endpoint(configuration);
        if (!string.IsNullOrWhiteSpace(endpoint))
        {
            _client = new EventGridPublisherClient(
                new Uri(endpoint),
                CreateCredential(configuration)
            );
        }
    }

    public bool IsConfigured => _client is not null;

    public static string? Endpoint(IConfiguration configuration) =>
        FirstNonEmpty(
            configuration["EVENT_GRID_DOMAIN_ENDPOINT"],
            configuration["EventGridDomainEndpoint"],
            configuration["EventGrid:domainEndpoint"]
        );

    public static TokenCredential CreateCredential(IConfiguration configuration)
    {
        var clientId = FirstNonEmpty(
            configuration["EVENT_GRID_CLIENT_ID"],
            configuration["EventGrid:clientId"],
            configuration["AZURE_CLIENT_ID"]
        );
        return string.IsNullOrWhiteSpace(clientId)
            ? new DefaultAzureCredential()
            : new ManagedIdentityCredential(ManagedIdentityId.FromUserAssignedClientId(clientId));
    }

    public static string TopicName(string eventType) => eventType.Replace('.', '-');

    public static EventGridEvent ToEventGridEvent(DomainEvent domainEvent)
    {
        ArgumentNullException.ThrowIfNull(domainEvent);
        if (!ActiveEventTypes.Contains(domainEvent.EventType))
            throw new InvalidOperationException(
                $"Event type '{domainEvent.EventType}' has no provisioned Event Grid domain topic."
            );
        return new EventGridEvent(
            domainEvent.Subject,
            domainEvent.EventType,
            DataVersion,
            BinaryData.FromBytes(
                System.Text.Json.JsonSerializer.SerializeToUtf8Bytes(Normalize(domainEvent.Data))
            )
        )
        {
            Id = domainEvent.ResolveId(),
            Topic = TopicName(domainEvent.EventType),
            EventTime = domainEvent.ResolveTime(),
        };
    }

    public async Task PublishAsync(
        DomainEvent domainEvent,
        CancellationToken cancellationToken = default
    )
    {
        if (_client is null)
            throw new InvalidOperationException("Event Grid publisher is not configured.");
        await _client.SendEventAsync(ToEventGridEvent(domainEvent), cancellationToken);
    }

    public void Dispose()
    {
        // EventGridPublisherClient does not hold disposable transport resources
        // owned by this wrapper beyond its internal pipeline.
    }

    private static Dictionary<string, object?> Normalize(
        IReadOnlyDictionary<string, object?>? data
    ) =>
        data?.ToDictionary(pair => pair.Key, pair => pair.Value, StringComparer.Ordinal)
        ?? new Dictionary<string, object?>(StringComparer.Ordinal);

    private static string? FirstNonEmpty(params string?[] values) =>
        values.FirstOrDefault(value => !string.IsNullOrWhiteSpace(value));
}

public sealed class ConfigurableEventPublisher(
    EventGridEventPublisher eventGrid,
    NullEventPublisher fallback,
    bool allowUnconfiguredFallback = true
) : IEventPublisher
{
    public bool FailClosed => !allowUnconfiguredFallback;

    public async Task PublishAsync(
        DomainEvent domainEvent,
        CancellationToken cancellationToken = default
    )
    {
        if (eventGrid.IsConfigured)
        {
            await eventGrid.PublishAsync(domainEvent, cancellationToken);
            return;
        }

        if (allowUnconfiguredFallback)
        {
            await fallback.PublishAsync(domainEvent, cancellationToken);
            return;
        }

        throw new InvalidOperationException(
            "Event Grid publisher is not configured; refusing to drop domain events in this environment."
        );
    }

    public static bool AllowUnconfiguredFallback(IConfiguration configuration)
    {
        var environment = FirstNonEmpty(
            configuration["DEPLOYMENT_ENVIRONMENT"],
            configuration["DOTNET_ENVIRONMENT"],
            configuration["ASPNETCORE_ENVIRONMENT"]
        ) ?? "dev";
        return string.Equals(environment.Trim(), "dev", StringComparison.OrdinalIgnoreCase);
    }

    private static string? FirstNonEmpty(params string?[] values) =>
        values.FirstOrDefault(value => !string.IsNullOrWhiteSpace(value));
}

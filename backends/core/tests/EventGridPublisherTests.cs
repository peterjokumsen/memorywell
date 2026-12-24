using System.Text.Json;
using Azure.Identity;
using MemoryWell.Core.Events;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Primitives;

namespace MemoryWell.Core.Tests;

public sealed class EventGridPublisherTests
{
    private sealed class StubConfiguration(Dictionary<string, string?> values) : IConfiguration
    {
        public string? this[string key]
        {
            get => values.GetValueOrDefault(key);
            set => values[key] = value;
        }

        public IEnumerable<IConfigurationSection> GetChildren() => [];

        public IChangeToken GetReloadToken() => new CancellationChangeToken(CancellationToken.None);

        public IConfigurationSection GetSection(string key) => throw new NotSupportedException();
    }

    [Fact]
    public void SerializesDomainEventIntoEventGridEnvelope()
    {
        var eventTime = new DateTimeOffset(2026, 12, 21, 10, 0, 0, TimeSpan.Zero);
        var domainEvent = new DomainEvent(
            "memory.recorded",
            "memories/m1",
            new Dictionary<string, object?>
            {
                ["memory_id"] = "m1",
                ["topic"] = "family",
                ["score"] = 0.5,
            },
            Id: "evt-1",
            Time: eventTime
        );

        var gridEvent = EventGridEventPublisher.ToEventGridEvent(domainEvent);
        using var data = JsonDocument.Parse(gridEvent.Data.ToString());

        Assert.Equal("evt-1", gridEvent.Id);
        Assert.Equal("memory.recorded", gridEvent.EventType);
        Assert.Equal("memory-recorded", gridEvent.Topic);
        Assert.Equal("memory-recorded", EventGridEventPublisher.TopicName("memory.recorded"));
        Assert.Equal("memories/m1", gridEvent.Subject);
        Assert.Equal("1.0", gridEvent.DataVersion);
        Assert.Equal(eventTime, gridEvent.EventTime);
        Assert.Equal("m1", data.RootElement.GetProperty("memory_id").GetString());
        Assert.Equal("family", data.RootElement.GetProperty("topic").GetString());
        Assert.Equal(0.5, data.RootElement.GetProperty("score").GetDouble());
    }

    [Fact]
    public void ReadsPublisherEndpointFromConfigurationAndUsesManagedIdentity()
    {
        var configured = new StubConfiguration(
            new Dictionary<string, string?>
            {
                ["EVENT_GRID_DOMAIN_ENDPOINT"] =
                    "https://evg-example.westeurope-1.eventgrid.azure.net/api/events",
                ["AZURE_CLIENT_ID"] = "00000000-0000-0000-0000-000000000001",
            }
        );
        var missing = new StubConfiguration([]);

        var publisher = new EventGridEventPublisher(configured);
        var unconfigured = new EventGridEventPublisher(missing);

        Assert.True(publisher.IsConfigured);
        Assert.Equal(
            "https://evg-example.westeurope-1.eventgrid.azure.net/api/events",
            EventGridEventPublisher.Endpoint(configured)
        );
        Assert.False(unconfigured.IsConfigured);
        Assert.IsType<ManagedIdentityCredential>(
            EventGridEventPublisher.CreateCredential(configured)
        );
        Assert.IsType<DefaultAzureCredential>(EventGridEventPublisher.CreateCredential(missing));
    }

    [Fact]
    public async Task UnconfiguredPublisherFailsExplicitlyWhileDevFallbackWorks()
    {
        var eventGrid = new EventGridEventPublisher(new StubConfiguration([]));
        var fallback = new ConfigurableEventPublisher(eventGrid, new NullEventPublisher());
        var domainEvent = new DomainEvent(
            "checkin.due",
            "chronicles/c1/contributors/u1",
            new Dictionary<string, object?>()
        );

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            eventGrid.PublishAsync(domainEvent)
        );
        await fallback.PublishAsync(domainEvent);
    }

    [Fact]
    public async Task ProductionPublisherFailsClosedWhenEventGridIsMissing()
    {
        var eventGrid = new EventGridEventPublisher(new StubConfiguration([]));
        var failClosed = new ConfigurableEventPublisher(
            eventGrid,
            new NullEventPublisher(),
            allowUnconfiguredFallback: false
        );
        var domainEvent = new DomainEvent(
            "memory.recorded",
            "memories/m1",
            new Dictionary<string, object?>()
        );

        var exception = await Assert.ThrowsAsync<InvalidOperationException>(() =>
            failClosed.PublishAsync(domainEvent)
        );
        Assert.Contains(
            "refusing to drop domain events",
            exception.Message,
            StringComparison.Ordinal
        );
        Assert.True(failClosed.FailClosed);
    }

    [Fact]
    public void UnconfiguredFallbackIsOnlyAllowedInDevelopment()
    {
        var dev = new StubConfiguration(
            new Dictionary<string, string?> { ["DEPLOYMENT_ENVIRONMENT"] = "dev" }
        );
        var prod = new StubConfiguration(
            new Dictionary<string, string?> { ["DEPLOYMENT_ENVIRONMENT"] = "prod" }
        );
        var defaultEnv = new StubConfiguration([]);

        Assert.True(ConfigurableEventPublisher.AllowUnconfiguredFallback(dev));
        Assert.True(ConfigurableEventPublisher.AllowUnconfiguredFallback(defaultEnv));
        Assert.False(ConfigurableEventPublisher.AllowUnconfiguredFallback(prod));
    }

    [Fact]
    public void RejectsEventTypesWithoutAProvisionedDomainTopic()
    {
        var domainEvent = new DomainEvent(
            "unknown.event",
            "subject",
            new Dictionary<string, object?>()
        );

        Assert.Throws<InvalidOperationException>(() =>
            EventGridEventPublisher.ToEventGridEvent(domainEvent)
        );
        Assert.True(EventGridEventPublisher.ActiveEventTypes.Contains("invite.claimed"));
    }
}

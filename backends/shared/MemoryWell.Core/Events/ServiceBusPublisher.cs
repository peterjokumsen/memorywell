using System.Text.Json;
using Azure.Core;
using Azure.Identity;
using Azure.Messaging.ServiceBus;
using Microsoft.Extensions.Configuration;

namespace MemoryWell.Core.Events;

public interface IServiceBusPublisher
{
    Task PublishAsync(
        string entity,
        IReadOnlyDictionary<string, object?> payload,
        string? messageId = null,
        CancellationToken cancellationToken = default);
}

public static class ServiceBusConfiguration
{
    public static string? ConnectionString(IConfiguration configuration) =>
        FirstNonEmpty(
            configuration["ServiceBusConnection"],
            configuration["SERVICEBUS_CONNECTION_STRING"]);

    public static string? FullyQualifiedNamespace(IConfiguration configuration) =>
        FirstNonEmpty(
            configuration["ServiceBusConnection:fullyQualifiedNamespace"],
            configuration["ServiceBusConnection__fullyQualifiedNamespace"],
            configuration["SERVICEBUS_FULLY_QUALIFIED_NAMESPACE"]);

    public static string? ClientId(IConfiguration configuration) =>
        FirstNonEmpty(
            configuration["ServiceBusConnection:clientId"],
            configuration["ServiceBusConnection__clientId"],
            configuration["AZURE_CLIENT_ID"]);

    public static bool IsConfigured(IConfiguration configuration) =>
        !string.IsNullOrWhiteSpace(ConnectionString(configuration))
        || !string.IsNullOrWhiteSpace(FullyQualifiedNamespace(configuration));

    public static ServiceBusClient CreateClient(IConfiguration configuration)
    {
        var connectionString = ConnectionString(configuration);
        if (!string.IsNullOrWhiteSpace(connectionString)
            && connectionString.Contains("Endpoint=", StringComparison.OrdinalIgnoreCase))
        {
            return new ServiceBusClient(connectionString);
        }

        var fullyQualifiedNamespace = FullyQualifiedNamespace(configuration);
        if (string.IsNullOrWhiteSpace(fullyQualifiedNamespace))
            throw new InvalidOperationException("Service Bus is not configured");

        var clientId = ClientId(configuration);
        TokenCredential credential = string.IsNullOrWhiteSpace(clientId)
            ? new DefaultAzureCredential()
            : new ManagedIdentityCredential(ManagedIdentityId.FromUserAssignedClientId(clientId));
        return new ServiceBusClient(fullyQualifiedNamespace, credential);
    }

    private static string? FirstNonEmpty(params string?[] values) =>
        values.FirstOrDefault(value => !string.IsNullOrWhiteSpace(value));
}

public sealed class AzureServiceBusPublisher(IConfiguration configuration) : IServiceBusPublisher, IDisposable
{
    private readonly Lock _gate = new();
    private ServiceBusClient? _client;

    public bool IsConfigured => ServiceBusConfiguration.IsConfigured(configuration);

    public async Task PublishAsync(
        string entity,
        IReadOnlyDictionary<string, object?> payload,
        string? messageId = null,
        CancellationToken cancellationToken = default)
    {
        var client = GetClient();
        await using var sender = client.CreateSender(entity);
        var body = JsonSerializer.Serialize(payload);
        var message = new ServiceBusMessage(body)
        {
            ContentType = "application/json",
            MessageId = messageId ?? Guid.NewGuid().ToString(),
        };
        await sender.SendMessageAsync(message, cancellationToken);
    }

    public void Dispose()
    {
        lock (_gate)
        {
            _client?.DisposeAsync().AsTask().GetAwaiter().GetResult();
            _client = null;
        }
    }

    private ServiceBusClient GetClient()
    {
        lock (_gate)
        {
            return _client ??= ServiceBusConfiguration.CreateClient(configuration);
        }
    }
}

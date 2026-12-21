using Azure.Core;
using Azure.Identity;
using Microsoft.Azure.Cosmos;
using Microsoft.Extensions.Configuration;

namespace MemoryWell.Core.Persistence;

public static class CosmosConfiguration
{
    public static string? Endpoint(IConfiguration configuration) =>
        FirstNonEmpty(
            configuration["COSMOS_ENDPOINT"],
            configuration["CosmosDBConnection:accountEndpoint"],
            configuration["CosmosDBConnection__accountEndpoint"]);

    public static string DatabaseName(IConfiguration configuration) =>
        FirstNonEmpty(
            configuration["COSMOS_DATABASE"],
            configuration["CosmosDBConnection:databaseName"],
            configuration["CosmosDB_name"],
            configuration["CosmosDBConnection__databaseName"]) ?? "memorywell";

    public static string? Key(IConfiguration configuration) =>
        FirstNonEmpty(
            configuration["COSMOS_KEY"],
            configuration["CosmosDBConnection:accountKey"],
            configuration["CosmosDBConnection__accountKey"]);

    public static string? ClientId(IConfiguration configuration) =>
        FirstNonEmpty(
            configuration["COSMOS_CLIENT_ID"],
            configuration["CosmosDBConnection:clientId"],
            configuration["CosmosDBConnection__clientId"],
            configuration["AZURE_CLIENT_ID"]);

    public static bool IsConfigured(IConfiguration configuration) =>
        !string.IsNullOrWhiteSpace(Endpoint(configuration));

    public static CosmosClient? CreateClient(IConfiguration configuration)
    {
        var endpoint = Endpoint(configuration);
        if (string.IsNullOrWhiteSpace(endpoint))
            return null;

        var options = new CosmosClientOptions();
        if (endpoint.Contains("localhost", StringComparison.OrdinalIgnoreCase)
            || configuration["COSMOS_DISABLE_SSL_VERIFY"] == "1")
        {
            options.ConnectionMode = ConnectionMode.Gateway;
#pragma warning disable S4830
            options.HttpClientFactory = () => new HttpClient(new HttpClientHandler
            {
                ServerCertificateCustomValidationCallback = HttpClientHandler.DangerousAcceptAnyServerCertificateValidator,
            });
#pragma warning restore S4830
        }

        var key = Key(configuration);
        if (!string.IsNullOrWhiteSpace(key))
            return new CosmosClient(endpoint, key, options);

        var clientId = ClientId(configuration);
        TokenCredential credential = string.IsNullOrWhiteSpace(clientId)
            ? new ManagedIdentityCredential(ManagedIdentityId.SystemAssigned)
            : new ManagedIdentityCredential(ManagedIdentityId.FromUserAssignedClientId(clientId));
        return new CosmosClient(endpoint, credential, options);
    }

    private static string? FirstNonEmpty(params string?[] values) =>
        values.FirstOrDefault(value => !string.IsNullOrWhiteSpace(value));
}

public sealed class CosmosMemoryStore : IMemoryStore, IDisposable
{
    private const string ContainerName = "memories";
    private readonly CosmosClient? _client;
    private readonly string _databaseName;

    public CosmosMemoryStore(IConfiguration configuration)
    {
        _client = CosmosConfiguration.CreateClient(configuration);
        _databaseName = CosmosConfiguration.DatabaseName(configuration);
    }

    public bool IsConfigured => _client is not null;

    public async Task<MemoryDocument> UpsertAsync(
        MemoryDocument memory,
        CancellationToken cancellationToken = default)
    {
        var container = await GetContainerAsync(cancellationToken);
        var response = await container.UpsertItemAsync(
            memory,
            new PartitionKey(memory.ChronicleId),
            cancellationToken: cancellationToken);
        return response.Resource;
    }

    public async Task<MemoryDocument?> GetAsync(
        string id,
        string? chronicleId,
        CancellationToken cancellationToken = default)
    {
        var container = await GetContainerAsync(cancellationToken);
        if (!string.IsNullOrWhiteSpace(chronicleId))
        {
            try
            {
                var response = await container.ReadItemAsync<MemoryDocument>(
                    id,
                    new PartitionKey(chronicleId),
                    cancellationToken: cancellationToken);
                return response.Resource;
            }
            catch (CosmosException exception) when (exception.StatusCode == System.Net.HttpStatusCode.NotFound)
            {
                return null;
            }
        }

        var query = new QueryDefinition("SELECT * FROM c WHERE c.id = @id").WithParameter("@id", id);
        using var iterator = container.GetItemQueryIterator<MemoryDocument>(query);
        while (iterator.HasMoreResults)
        {
            var page = await iterator.ReadNextAsync(cancellationToken);
            var first = page.FirstOrDefault();
            if (first is not null)
                return first;
        }

        return null;
    }

    public async Task<IReadOnlyList<MemoryDocument>> ListAsync(
        string chronicleId,
        CancellationToken cancellationToken = default)
    {
        var container = await GetContainerAsync(cancellationToken);
        var query = new QueryDefinition(
            "SELECT * FROM c WHERE c.chronicleId = @chronicleId AND (NOT IS_DEFINED(c.isDeleted) OR c.isDeleted = false)")
            .WithParameter("@chronicleId", chronicleId);
        var results = new List<MemoryDocument>();
        using var iterator = container.GetItemQueryIterator<MemoryDocument>(
            query,
            requestOptions: new QueryRequestOptions { PartitionKey = new PartitionKey(chronicleId) });
        while (iterator.HasMoreResults)
        {
            var page = await iterator.ReadNextAsync(cancellationToken);
            results.AddRange(page);
        }

        return results;
    }

    public void Dispose() => _client?.Dispose();

    private async Task<Container> GetContainerAsync(CancellationToken cancellationToken)
    {
        if (_client is null)
            throw new InvalidOperationException("Cosmos not configured");
        var database = await _client.CreateDatabaseIfNotExistsAsync(
            _databaseName,
            cancellationToken: cancellationToken);
        var response = await database.Database.CreateContainerIfNotExistsAsync(
            new ContainerProperties(ContainerName, "/chronicleId"),
            cancellationToken: cancellationToken);
        return response.Container;
    }
}

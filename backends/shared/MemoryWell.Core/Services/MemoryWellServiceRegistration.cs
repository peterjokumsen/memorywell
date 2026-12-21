using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;

namespace MemoryWell.Core.Services;

public static class MemoryWellServiceRegistration
{
    public static IServiceCollection AddMemoryWellCore(
        this IServiceCollection services,
        IConfiguration configuration,
        Func<IServiceProvider, IMemoryStore>? memoryStoreFactory = null,
        Func<IServiceProvider, IDocumentStore>? documentStoreFactory = null,
        Func<IServiceProvider, IMemoryMirror>? mirrorFactory = null)
    {
        services.AddSingleton(configuration);
        services.AddSingleton<IChatCompletionClient>(_ => new AzureOpenAiChatCompletionClient(configuration));
        services.AddSingleton<IEmbeddingClient>(_ => new AzureOpenAiEmbeddingClient(configuration));
        services.AddSingleton<IEventPublisher, NullEventPublisher>();

        services.AddSingleton<IMemoryStore>(sp =>
            memoryStoreFactory is not null
                ? memoryStoreFactory(sp)
                : CosmosConfiguration.IsConfigured(configuration)
                    ? new CosmosMemoryStore(configuration)
                    : new InMemoryMemoryStore());
        services.AddSingleton<IDocumentStore>(sp =>
            documentStoreFactory is not null
                ? documentStoreFactory(sp)
                : CosmosConfiguration.IsConfigured(configuration)
                    ? new CosmosDocumentStore(configuration)
                    : new InMemoryDocumentStore());
        services.AddSingleton<IMemoryMirror>(sp =>
            mirrorFactory is not null
                ? mirrorFactory(sp)
                : string.IsNullOrWhiteSpace(configuration["POSTGRES_CONNECTION_STRING"])
                    ? new InMemoryMemoryMirror()
                    : new PostgresMemoryMirror(configuration));

        services.AddSingleton<IMemoryRepository, MemoryRepository>();
        services.AddSingleton<IMemoryRetriever, RagMemoryRetriever>();
        services.AddSingleton<PromptContextService>();
        services.AddSingleton<GuardianProcessingService>();
        services.AddSingleton<IMemoryWriter, MemoryProcessingService>();
        services.AddSingleton<DigestService>();
        services.AddSingleton<MemoryChangeFeedProcessor>();
        services.AddSingleton<GuardianMessageHandler>();
        services.AddSingleton<MemoryDigestHandler>();
        return services;
    }
}

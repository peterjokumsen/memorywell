using MemoryWell.Core.Agents;
using MemoryWell.Core.Events;
using MemoryWell.Core.Persistence;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;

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
        services.AddSingleton<EventGridEventPublisher>();
        services.AddSingleton<IEventPublisher>(sp => new ConfigurableEventPublisher(
            sp.GetRequiredService<EventGridEventPublisher>(),
            new NullEventPublisher(sp.GetService<ILogger<NullEventPublisher>>())));
        services.AddSingleton<IServiceBusPublisher, AzureServiceBusPublisher>();

        services.AddSingleton<IMemoryStore>(sp =>
            CreateMemoryStore(sp, configuration, memoryStoreFactory));
        services.AddSingleton<IDocumentStore>(sp =>
            CreateDocumentStore(sp, configuration, documentStoreFactory));
        services.AddSingleton<IMemoryMirror>(sp =>
            CreateMemoryMirror(sp, configuration, mirrorFactory));

        services.AddSingleton<IMemoryRepository, MemoryRepository>();
        services.AddSingleton<IMemoryRetriever, RagMemoryRetriever>();
        services.AddSingleton<PromptContextService>();
        services.AddSingleton<GuardianProcessingService>();
        services.AddSingleton<IMemoryWriter, MemoryProcessingService>();
        services.AddSingleton<DigestService>();
        services.AddSingleton<MemoryChangeFeedProcessor>();
        services.AddSingleton<GuardianMessageHandler>();
        services.AddSingleton<MemoryDigestHandler>();
        services.AddSingleton<MemoryWriterHandler>();
        services.AddSingleton<OwnerReviewMessageHandler>();
        services.AddSingleton<AliasRequestedMessageHandler>();
        services.AddSingleton<AliasUpdatedMessageHandler>();
        services.AddSingleton<CadenceEventService>();
        services.AddSingleton<CadencePromptService>();
        services.AddSingleton<EventGridHandlerService>();
        return services;
    }

    private static IMemoryStore CreateMemoryStore(
        IServiceProvider services,
        IConfiguration configuration,
        Func<IServiceProvider, IMemoryStore>? factory)
    {
        if (factory is not null)
            return factory(services);
        return CosmosConfiguration.IsConfigured(configuration)
            ? new CosmosMemoryStore(configuration)
            : new InMemoryMemoryStore();
    }

    private static IDocumentStore CreateDocumentStore(
        IServiceProvider services,
        IConfiguration configuration,
        Func<IServiceProvider, IDocumentStore>? factory)
    {
        if (factory is not null)
            return factory(services);
        return CosmosConfiguration.IsConfigured(configuration)
            ? new CosmosDocumentStore(configuration)
            : new InMemoryDocumentStore();
    }

    private static IMemoryMirror CreateMemoryMirror(
        IServiceProvider services,
        IConfiguration configuration,
        Func<IServiceProvider, IMemoryMirror>? factory)
    {
        if (factory is not null)
            return factory(services);
        return string.IsNullOrWhiteSpace(configuration["POSTGRES_CONNECTION_STRING"])
            ? new InMemoryMemoryMirror()
            : new PostgresMemoryMirror(configuration);
    }
}

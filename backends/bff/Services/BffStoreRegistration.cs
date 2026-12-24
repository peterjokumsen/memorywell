using Microsoft.Extensions.DependencyInjection;

namespace MemoryWell.Bff.Services;

public static class BffStoreRegistration
{
    public static IServiceCollection AddBffCosmosStore(
        this IServiceCollection services,
        string? inMemoryFlag
    )
    {
        if (string.Equals(inMemoryFlag, "1", StringComparison.OrdinalIgnoreCase))
            services.AddSingleton<IBffCosmosStore, InMemoryBffCosmosStore>();
        else
            services.AddSingleton<IBffCosmosStore, CosmosEntityStore>();

        return services;
    }
}

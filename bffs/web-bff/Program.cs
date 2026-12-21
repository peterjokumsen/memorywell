using MemoryWell.Core.Services;
using MemoryWell.WebBff.Services;
using Microsoft.ApplicationInsights.WorkerService;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;

var host = new HostBuilder()
    .ConfigureFunctionsWorkerDefaults()
    .ConfigureAppConfiguration((_, configuration) => configuration.AddEnvironmentVariables())
    .ConfigureServices((context, services) =>
    {
        services.AddApplicationInsightsTelemetryWorkerService();
        services.ConfigureFunctionsApplicationInsights();
        services.AddBffCosmosStore(Environment.GetEnvironmentVariable("BFF_USE_IN_MEMORY_STORE"));
        services.AddSingleton(BffCorsPolicy.FromEnvironment(
            string.Equals(
                Environment.GetEnvironmentVariable("AZURE_FUNCTIONS_ENVIRONMENT"),
                "Development",
                StringComparison.OrdinalIgnoreCase)));
        services.AddSingleton<BffAuthorizationService>();
        services.AddMemoryWellCore(
            context.Configuration,
            memoryStoreFactory: sp => new BffMemoryStore(sp.GetRequiredService<IBffCosmosStore>()),
            documentStoreFactory: sp => new BffDocumentStore(sp.GetRequiredService<IBffCosmosStore>()));
        services.AddSingleton<BffCrudService>();
    })
    .Build();

await host.RunAsync();

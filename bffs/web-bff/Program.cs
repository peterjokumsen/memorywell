using MemoryWell.WebBff.Services;
using Microsoft.ApplicationInsights.WorkerService;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;

var host = new HostBuilder()
    .ConfigureFunctionsWorkerDefaults()
    .ConfigureServices(services =>
    {
        services.AddApplicationInsightsTelemetryWorkerService();
        services.ConfigureFunctionsApplicationInsights();
        if (string.Equals(
            Environment.GetEnvironmentVariable("BFF_USE_IN_MEMORY_STORE"),
            "1",
            StringComparison.OrdinalIgnoreCase))
        {
            services.AddSingleton<IBffCosmosStore, InMemoryBffCosmosStore>();
        }
        else
        {
            services.AddSingleton<IBffCosmosStore, CosmosEntityStore>();
        }
        services.AddSingleton<BffCrudService>();
    })
    .Build();

await host.RunAsync();

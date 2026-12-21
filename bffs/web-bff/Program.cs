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
        services.AddBffCosmosStore(Environment.GetEnvironmentVariable("BFF_USE_IN_MEMORY_STORE"));
        services.AddSingleton(BffCorsPolicy.FromEnvironment(
            string.Equals(
                Environment.GetEnvironmentVariable("AZURE_FUNCTIONS_ENVIRONMENT"),
                "Development",
                StringComparison.OrdinalIgnoreCase)));
        services.AddSingleton<BffAuthorizationService>();
        services.AddSingleton<BffCrudService>();
    })
    .Build();

await host.RunAsync();

using MemoryWell.Core.Services;
using MemoryWell.WebBff.Services;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.OpenTelemetry;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;

var host = new HostBuilder()
    .ConfigureFunctionsWorkerDefaults()
    .ConfigureAppConfiguration((_, configuration) => configuration.AddEnvironmentVariables())
    .ConfigureServices((context, services) =>
    {
        services.AddMemoryWellTelemetry(
            context.Configuration,
            "memorywell-bff",
            typeof(Program).Assembly,
            addFunctionsInstrumentation: true,
            configure: telemetry => telemetry.UseFunctionsWorkerDefaults());
        services.AddBffCosmosStore(Environment.GetEnvironmentVariable("BFF_USE_IN_MEMORY_STORE"));
        services.AddSingleton(BffCorsPolicy.FromEnvironment(
            string.Equals(
                Environment.GetEnvironmentVariable("AZURE_FUNCTIONS_ENVIRONMENT"),
                "Development",
                StringComparison.OrdinalIgnoreCase)));
        services.AddSingleton<BffAuthorizationService>();
        services.AddSingleton<BffReviewService>();
        services.AddMemoryWellCore(
            context.Configuration,
            memoryStoreFactory: sp => new BffMemoryStore(sp.GetRequiredService<IBffCosmosStore>()),
            documentStoreFactory: sp => new BffDocumentStore(sp.GetRequiredService<IBffCosmosStore>()));
        services.AddSingleton<BffCrudService>();
    })
    .Build();

await host.RunAsync();

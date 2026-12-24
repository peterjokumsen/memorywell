using MemoryWell.Core.Services;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.OpenTelemetry;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;

var host = new HostBuilder()
    .ConfigureFunctionsWorkerDefaults()
    .ConfigureAppConfiguration((_, configuration) => configuration.AddEnvironmentVariables())
    .ConfigureServices(
        (context, services) =>
        {
            services.AddMemoryWellTelemetry(
                context.Configuration,
                "memorywell-functions",
                typeof(Program).Assembly,
                addFunctionsInstrumentation: true,
                configure: telemetry => telemetry.UseFunctionsWorkerDefaults()
            );
            services.AddMemoryWellCore(context.Configuration);
        }
    )
    .Build();

await host.RunAsync();

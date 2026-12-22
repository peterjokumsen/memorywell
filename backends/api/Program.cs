using MemoryWell.Api.Endpoints;
using MemoryWell.Api.Services;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Services;
using MemoryWell.Core.Security;

var builder = WebApplication.CreateBuilder(args);
builder.Services.AddOpenApi();
var corsSettings = CorsPolicySettings.FromConfiguration(builder.Configuration, builder.Environment.IsDevelopment());
builder.Services.AddCors(options =>
    options.AddDefaultPolicy(policy =>
        policy.SetIsOriginAllowed(corsSettings.IsAllowed)
            .AllowCredentials()
            .AllowAnyMethod()
            .AllowAnyHeader()));
builder.Services.AddHttpClient("azure-openai", client => client.Timeout = TimeSpan.FromSeconds(30));
builder.Services.AddHttpClient("services", client => client.Timeout = TimeSpan.FromSeconds(30));
builder.Services.AddHttpClient("functions", client => client.Timeout = TimeSpan.FromSeconds(30));
builder.Services.AddMemoryWellCore(builder.Configuration);
builder.Services.AddSingleton<IUpstreamProxy, UpstreamProxy>();
builder.Services.AddMemoryWellTelemetry(
    builder.Configuration,
    "memorywell-api",
    typeof(Program).Assembly,
    addAspNetCoreInstrumentation: true);

var app = builder.Build();

app.UseCors();
app.UseMiddleware<PrincipalAuthenticationMiddleware>();
app.MapOpenApi("/openapi.json");
AgentEndpoints.Map(app);
MemoryEndpoints.Map(app);
ProxyEndpoints.Map(app);

await app.RunAsync();

public partial class Program
{
    protected Program() { }
}

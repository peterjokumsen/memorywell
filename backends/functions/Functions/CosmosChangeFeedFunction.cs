using Microsoft.Azure.Functions.Worker;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Functions.Functions;

public sealed class CosmosChangeFeedFunction(ILogger<CosmosChangeFeedFunction> logger)
{
    [Function("cosmos_changefeed")]
    public void Run(
        [CosmosDBTrigger(
            databaseName: "memorywell",
            containerName: "memories",
            Connection = "CosmosDBConnection",
            LeaseContainerName = "leases",
            LeaseDatabaseName = "memorywell",
            CreateLeaseContainerIfNotExists = false,
            StartFromBeginning = false)]
        IReadOnlyList<JObject> documents)
    {
        foreach (var document in documents)
        {
            if (logger.IsEnabled(LogLevel.Information))
            {
                logger.LogInformation(
                    "change feed: id={Id} chronicleId={ChronicleId}",
                    document["id"]?.Value<string>(),
                    document["chronicleId"]?.Value<string>());
            }
        }
    }
}

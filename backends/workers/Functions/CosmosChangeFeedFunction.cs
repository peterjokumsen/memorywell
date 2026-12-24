using MemoryWell.Core.Persistence;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Extensions.Logging;
using Newtonsoft.Json.Linq;

namespace MemoryWell.Workers.Functions;

public sealed class CosmosChangeFeedFunction(
    MemoryChangeFeedProcessor processor,
    ILogger<CosmosChangeFeedFunction> logger
)
{
    [Function("cosmos_changefeed")]
    public async Task Run(
        [CosmosDBTrigger(
            databaseName: "memorywell",
            containerName: "memories",
            Connection = "CosmosDBConnection",
            LeaseContainerName = "leases",
            LeaseDatabaseName = "memorywell",
            CreateLeaseContainerIfNotExists = false,
            StartFromBeginning = false
        )]
            IReadOnlyList<JObject> documents,
        CancellationToken cancellationToken
    )
    {
        if (documents.Count == 0)
            return;

        var processed = await processor.ProcessAsync(documents, cancellationToken);
        if (logger.IsEnabled(LogLevel.Information))
            logger.LogInformation(
                "change feed processed {Processed} of {Count} memory documents",
                processed,
                documents.Count
            );
    }
}

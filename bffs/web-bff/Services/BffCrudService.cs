using System.Globalization;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MemoryWell.WebBff.Services;

public sealed class BffCrudService(IBffCosmosStore store)
{
    private static readonly string[] FilterFields = ["householdId", "chronicleId", "contributorId"];

    public async Task<BffResult> CollectionAsync(
        string entityName,
        string method,
        IReadOnlyDictionary<string, string> query,
        JObject? body,
        CancellationToken cancellationToken)
    {
        if (method == "OPTIONS")
            return new BffResult(204, AddCors: true);
        if (!store.IsConfigured)
            return BffResult.Text(503, "Cosmos not configured");

        var entity = BffEntities.Get(entityName);
        if (method == "GET")
        {
            var filters = FilterFields
                .Where(field => query.TryGetValue(field, out var value) && !string.IsNullOrEmpty(value))
                .ToDictionary(field => field, field => query[field]);
            var documents = await store.ListAsync(entityName, filters, cancellationToken);
            if (!query.TryGetValue("includeDeleted", out var includeDeleted) || includeDeleted != "true")
                documents = documents.Where(document => !IsDeleted(document)).ToArray();
            return BffResult.Json(200, JsonConvert.SerializeObject(documents));
        }

        body ??= new JObject();
        foreach (var field in entity.RequiredFields)
        {
            var value = body[field];
            var missing = value is null
                || value.Type == JTokenType.Null
                || (value.Type == JTokenType.String && string.IsNullOrWhiteSpace(value.Value<string>()));
            if (missing)
                return BffResult.Text(400, $"Missing {field}");
        }

        var created = new JObject
        {
            ["id"] = Guid.NewGuid().ToString(),
            ["createdAt"] = UtcNowString(),
        };
        foreach (var pair in entity.Defaults)
            created[pair.Key] = pair.Value is null ? JValue.CreateNull() : JToken.FromObject(pair.Value);
        foreach (var pair in body)
        {
            if (pair.Key is not ("id" or "createdAt"))
                created[pair.Key] = pair.Value?.DeepClone();
        }

        await store.UpsertAsync(entityName, created, cancellationToken);
        return BffResult.Json(201, created.ToString());
    }

    public async Task<BffResult> ItemAsync(
        string entityName,
        string id,
        string method,
        IReadOnlyDictionary<string, string> query,
        JObject? body,
        CancellationToken cancellationToken)
    {
        if (method == "OPTIONS")
            return new BffResult(204, AddCors: true);
        if (!store.IsConfigured)
            return BffResult.Text(503, "Cosmos not configured");

        var entity = BffEntities.Get(entityName);
        query.TryGetValue("householdId", out var householdId);
        query.TryGetValue("chronicleId", out var chronicleId);
        var partitionKey = householdId ?? chronicleId;

        if (method == "GET")
        {
            var document = await store.FindAsync(entityName, id, partitionKey, cancellationToken);
            if (document is null || (IsDeleted(document) && !IncludeDeleted(query)))
                return BffResult.Text(404, "Not found");
            return BffResult.Json(200, document.ToString());
        }

        var existing = await store.FindAsync(entityName, id, null, cancellationToken);
        if (existing is null)
            return BffResult.Text(404, "Not found");

        if (method == "DELETE")
        {
            existing["deletedAt"] = UtcNowString();
            existing["isDeleted"] = true;
            await store.UpsertAsync(entityName, existing, cancellationToken);
            return new BffResult(204, AddCors: true);
        }

        body ??= new JObject();
        if (method == "PUT")
        {
            var replacement = new JObject
            {
                ["id"] = id,
                ["createdAt"] = existing["createdAt"]?.DeepClone() ?? JValue.CreateString(UtcNowString()),
            };
            foreach (var pair in body)
            {
                if (pair.Key is not ("id" or "createdAt"))
                    replacement[pair.Key] = pair.Value?.DeepClone();
            }

            if (entity.PartitionKeyField != "id" && replacement[entity.PartitionKeyField] is null)
                replacement[entity.PartitionKeyField] = existing[entity.PartitionKeyField]?.DeepClone();

            await store.UpsertAsync(entityName, replacement, cancellationToken);
            return BffResult.Json(200, replacement.ToString());
        }

        foreach (var pair in body)
        {
            if (pair.Key is not ("id" or "createdAt"))
                existing[pair.Key] = pair.Value?.DeepClone();
        }

        await store.UpsertAsync(entityName, existing, cancellationToken);
        return BffResult.Json(200, existing.ToString());
    }

    public static bool IsDeleted(JObject document) =>
        IsTruthy(document["isDeleted"]) || IsTruthy(document["deletedAt"]);

    private static bool IncludeDeleted(IReadOnlyDictionary<string, string> query) =>
        query.TryGetValue("includeDeleted", out var includeDeleted) && includeDeleted == "true";

    private static string UtcNowString() =>
        DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss.ffffff'Z'", CultureInfo.InvariantCulture);

    private static bool IsTruthy(JToken? value) =>
        value?.Type switch
        {
            JTokenType.Boolean => value.Value<bool>(),
            JTokenType.Integer => value.Value<long>() != 0,
            JTokenType.Float => value.Value<double>() != 0,
            JTokenType.String => !string.IsNullOrEmpty(value.Value<string>()),
            JTokenType.Array => value.HasValues,
            JTokenType.Object => value.HasValues,
            _ => false,
        };
}

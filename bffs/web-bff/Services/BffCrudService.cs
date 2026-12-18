using System.Globalization;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MemoryWell.WebBff.Services;

public sealed class BffCrudService(IBffCosmosStore store)
{
    private const string CreatedAtField = "createdAt";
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
            return await GetCollectionAsync(entity, query, cancellationToken);

        var validation = ValidateRequiredFields(entity, body);
        if (validation is not null)
            return validation;

        var created = BuildCreatedDocument(entity, body);
        await store.UpsertAsync(entityName, created, cancellationToken);
        return BffResult.Json(201, created.ToString());
    }

    private async Task<BffResult> GetCollectionAsync(
        EntityDefinition entity,
        IReadOnlyDictionary<string, string> query,
        CancellationToken cancellationToken)
    {
        var filters = FilterFields
            .Where(field => query.TryGetValue(field, out var value) && !string.IsNullOrEmpty(value))
            .ToDictionary(field => field, field => query[field]);
        var documents = await store.ListAsync(entity.Name, filters, cancellationToken);
        if (!query.TryGetValue("includeDeleted", out var includeDeleted) || includeDeleted != "true")
            documents = documents.Where(document => !IsDeleted(document)).ToArray();
        return BffResult.Json(200, JsonConvert.SerializeObject(documents));
    }

    private static BffResult? ValidateRequiredFields(EntityDefinition entity, JObject? body)
    {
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

        return null;
    }

    private static JObject BuildCreatedDocument(EntityDefinition entity, JObject? body)
    {
        body ??= new JObject();
        var created = new JObject
        {
            ["id"] = Guid.NewGuid().ToString(),
            [CreatedAtField] = UtcNowString(),
        };
        foreach (var pair in entity.Defaults)
            created[pair.Key] = pair.Value is null ? JValue.CreateNull() : JToken.FromObject(pair.Value);
        foreach (var pair in body.Properties().Where(pair => pair.Name is not ("id" or CreatedAtField)))
            created[pair.Name] = pair.Value?.DeepClone();

        return created;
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
            return await GetItemAsync(entityName, id, partitionKey, query, cancellationToken);

        var existing = await store.FindAsync(entityName, id, null, cancellationToken);
        if (existing is null)
            return BffResult.Text(404, "Not found");

        if (method == "DELETE")
            return await DeleteItemAsync(entityName, existing, cancellationToken);

        body ??= new JObject();
        if (method == "PUT")
            return await PutItemAsync(entityName, id, entity, body, existing, cancellationToken);

        foreach (var pair in body.Properties().Where(pair => pair.Name is not ("id" or CreatedAtField)))
            existing[pair.Name] = pair.Value?.DeepClone();

        await store.UpsertAsync(entityName, existing, cancellationToken);
        return BffResult.Json(200, existing.ToString());
    }

    private async Task<BffResult> GetItemAsync(
        string entityName,
        string id,
        string? partitionKey,
        IReadOnlyDictionary<string, string> query,
        CancellationToken cancellationToken)
    {
        var document = await store.FindAsync(entityName, id, partitionKey, cancellationToken);
        if (document is null || (IsDeleted(document) && !IncludeDeleted(query)))
            return BffResult.Text(404, "Not found");
        return BffResult.Json(200, document.ToString());
    }

    private async Task<BffResult> DeleteItemAsync(
        string entityName,
        JObject existing,
        CancellationToken cancellationToken)
    {
        existing["deletedAt"] = UtcNowString();
        existing["isDeleted"] = true;
        await store.UpsertAsync(entityName, existing, cancellationToken);
        return new BffResult(204, AddCors: true);
    }

    private async Task<BffResult> PutItemAsync(
        string entityName,
        string id,
        EntityDefinition entity,
        JObject body,
        JObject existing,
        CancellationToken cancellationToken)
    {
        var replacement = new JObject
        {
            ["id"] = id,
            [CreatedAtField] = existing[CreatedAtField]?.DeepClone() ?? JValue.CreateString(UtcNowString()),
        };
        foreach (var pair in body.Properties().Where(pair => pair.Name is not ("id" or CreatedAtField)))
            replacement[pair.Name] = pair.Value?.DeepClone();

        if (entity.PartitionKeyField != "id" && replacement[entity.PartitionKeyField] is null)
            replacement[entity.PartitionKeyField] = existing[entity.PartitionKeyField]?.DeepClone();

        await store.UpsertAsync(entityName, replacement, cancellationToken);
        return BffResult.Json(200, replacement.ToString());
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

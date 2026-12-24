using System.Text;
using System.Text.Json;
using Microsoft.Azure.Functions.Worker;
using Microsoft.Azure.Functions.Worker.Http;

namespace MemoryWell.Bff.Functions;

public static class OpenApiFunction
{
    [Function("openapi")]
    public static async Task<HttpResponseData> GetOpenApi(
        [HttpTrigger(AuthorizationLevel.Anonymous, "get", Route = "openapi.json")]
            HttpRequestData request,
        CancellationToken cancellationToken
    )
    {
        var response = request.CreateResponse(System.Net.HttpStatusCode.OK);
        response.Headers.Add("Content-Type", OpenApiContract.ApplicationJsonMediaType);
        await response.WriteStringAsync(OpenApiContract.Build(), cancellationToken);
        return response;
    }
}

public static class OpenApiContract
{
    private const string HouseholdIdField = "householdId";
    private const string ChronicleIdField = "chronicleId";
    private const string StringType = "string";
    private const string ObjectType = "object";
    internal const string ApplicationJsonMediaType = "application/json";
    private const string NoContentDescription = "No Content";
    private const string UnauthorizedDescription = "Unauthorized";
    private const string ForbiddenDescription = "Forbidden";
    private const string ChronicleIdSnakeField = "chronicle_id";
    private const string ContributorIdSnakeField = "contributor_id";
    private const string AliasField = "alias";
    private const string OptionsKey = "options";
    private static readonly IReadOnlyList<(string Name, string[] Required)> Entities =
    [
        ("households", ["name"]),
        ("chronicles", ["name", HouseholdIdField]),
        ("contributors", ["name", HouseholdIdField]),
        ("invites", [HouseholdIdField]),
        ("prompts", [ChronicleIdField]),
        ("memories", [ChronicleIdField]),
        ("transcripts", [ChronicleIdField]),
        ("flags", [ChronicleIdField]),
        ("aliasHistory", [ChronicleIdField]),
    ];

    public static string Build()
    {
        var paths = new Dictionary<string, object>();
        var schemas = new Dictionary<string, object>();
        foreach (var (name, required) in Entities)
        {
            var schemaName = char.ToUpperInvariant(name[0]) + name[1..];
            var routeName = ToKebabCase(name);
            var properties = new Dictionary<string, object>
            {
                ["id"] = new { type = StringType },
                ["createdAt"] = new { type = StringType, format = "date-time" },
                ["updatedAt"] = new { type = StringType, format = "date-time" },
                ["isDeleted"] = new { type = "boolean" },
                ["deletedAt"] = new
                {
                    type = StringType,
                    format = "date-time",
                    nullable = true,
                },
            };
            foreach (var field in required)
                properties.TryAdd(field, new { type = StringType });

            schemas[schemaName] = new
            {
                type = ObjectType,
                properties,
                required = required.Distinct().ToArray(),
                additionalProperties = true,
            };

            var collectionPath = $"/api/{routeName}";
            var itemPath = $"/api/{routeName}/{{id}}";
            paths[collectionPath] = new Dictionary<string, object>
            {
                ["get"] = new
                {
                    parameters = ListParameters(),
                    responses = Responses(("200", "OK")),
                },
                ["post"] = new
                {
                    requestBody = new
                    {
                        required = true,
                        content = new Dictionary<string, object>
                        {
                            [ApplicationJsonMediaType] = new
                            {
                                schema = new Dictionary<string, string>
                                {
                                    ["$ref"] = $"#/components/schemas/{schemaName}",
                                },
                            },
                        },
                    },
                    responses = Responses(("201", "Created")),
                },
                [OptionsKey] = new { responses = Responses(("204", NoContentDescription)) },
            };

            var itemParameter = new[]
            {
                new
                {
                    name = "id",
                    @in = "path",
                    required = true,
                    schema = new { type = StringType },
                },
            };
            paths[itemPath] = new Dictionary<string, object>
            {
                ["get"] = new
                {
                    parameters = itemParameter,
                    responses = Responses(("200", "OK"), ("404", "Not Found")),
                },
                ["put"] = new
                {
                    parameters = itemParameter,
                    requestBody = ItemRequestBody(schemaName),
                    responses = Responses(("200", "OK")),
                },
                ["patch"] = new
                {
                    parameters = itemParameter,
                    requestBody = ItemRequestBody(schemaName),
                    responses = Responses(("200", "OK")),
                },
                ["delete"] = new
                {
                    parameters = itemParameter,
                    responses = Responses(("204", NoContentDescription)),
                },
                [OptionsKey] = new { responses = Responses(("204", NoContentDescription)) },
            };
        }

        paths["/api/invites/claim"] = new Dictionary<string, object>
        {
            ["post"] = new
            {
                requestBody = new
                {
                    required = true,
                    content = new Dictionary<string, object>
                    {
                        [ApplicationJsonMediaType] = new
                        {
                            schema = new
                            {
                                type = ObjectType,
                                properties = new Dictionary<string, object>
                                {
                                    ["token"] = new { type = StringType },
                                    ["displayAlias"] = new { type = StringType },
                                },
                                required = new[] { "token", "displayAlias" },
                            },
                        },
                    },
                },
                responses = Responses(
                    ("200", "OK"),
                    ("400", "Bad Request"),
                    ("401", UnauthorizedDescription),
                    ("409", "Conflict"),
                    ("410", "Gone"),
                    ("429", "Too Many Requests")
                ),
            },
            [OptionsKey] = new { responses = Responses(("204", NoContentDescription)) },
        };

        paths["/api/review/alias/{flagId}/apply"] = new Dictionary<string, object>
        {
            ["post"] = new
            {
                parameters = new[]
                {
                    new
                    {
                        name = "flagId",
                        @in = "path",
                        required = true,
                        schema = new { type = StringType },
                    },
                },
                responses = Responses(
                    ("200", "OK"),
                    ("400", "Bad Request"),
                    ("401", UnauthorizedDescription),
                    ("403", ForbiddenDescription),
                    ("404", "Not Found"),
                    ("409", "Conflict")
                ),
            },
            [OptionsKey] = new { responses = Responses(("204", NoContentDescription)) },
        };

        AddAgentOperations(paths);

        AddSessionOperations(paths);

        return JsonSerializer.Serialize(
            new
            {
                openapi = "3.0.0",
                info = new { title = "Memorywell BFF", version = "1.0.0" },
                paths,
                components = new { schemas = AddSessionSchema(schemas) },
            }
        );
    }

    private static void AddSessionOperations(Dictionary<string, object> paths)
    {
        paths["/api/session"] = new Dictionary<string, object>
        {
            ["get"] = new
            {
                responses = new Dictionary<string, object>
                {
                    ["200"] = new
                    {
                        description = "OK",
                        content = new Dictionary<string, object>
                        {
                            [ApplicationJsonMediaType] = new
                            {
                                schema = new Dictionary<string, string>
                                {
                                    ["$ref"] = "#/components/schemas/Session",
                                },
                            },
                        },
                    },
                    ["401"] = new { description = UnauthorizedDescription },
                    ["503"] = new { description = "Service Unavailable" },
                },
            },
            [OptionsKey] = new { responses = Responses(("204", NoContentDescription)) },
        };
    }

    private static Dictionary<string, object> AddSessionSchema(Dictionary<string, object> schemas)
    {
        schemas["Session"] = new
        {
            type = ObjectType,
            properties = new Dictionary<string, object>
            {
                ["status"] = new
                {
                    type = StringType,
                    @enum = new[] { "ready", "setup_required", "unassigned" },
                },
                ["user"] = new
                {
                    type = ObjectType,
                    properties = new Dictionary<string, object>
                    {
                        ["userId"] = new { type = StringType },
                        ["displayName"] = new { type = StringType },
                        ["identityProvider"] = new { type = StringType },
                    },
                    required = new[] { "userId", "displayName", "identityProvider" },
                    additionalProperties = false,
                },
                ["memberships"] = new
                {
                    type = "array",
                    items = new
                    {
                        type = ObjectType,
                        properties = new Dictionary<string, object>
                        {
                            ["householdId"] = new { type = StringType },
                            ["contributorId"] = new { type = StringType },
                            ["role"] = new { type = StringType },
                        },
                        required = new[] { "householdId", "contributorId", "role" },
                        additionalProperties = false,
                    },
                },
                ["canInitializeHousehold"] = new { type = "boolean" },
            },
            required = new[] { "status", "user", "memberships", "canInitializeHousehold" },
            additionalProperties = false,
        };
        return schemas;
    }

    private static void AddAgentOperations(Dictionary<string, object> paths)
    {
        paths["/api/health"] = new Dictionary<string, object>
        {
            ["get"] = new { responses = Responses(("200", "OK")) },
        };
        paths["/api/ready"] = new Dictionary<string, object>
        {
            ["get"] = new { responses = Responses(("200", "OK")) },
        };
        paths["/api/prompts/generate"] = new Dictionary<string, object>
        {
            ["post"] = new
            {
                requestBody = new
                {
                    required = true,
                    content = new Dictionary<string, object>
                    {
                        [ApplicationJsonMediaType] = new
                        {
                            schema = new
                            {
                                type = ObjectType,
                                properties = new Dictionary<string, object>
                                {
                                    [ChronicleIdSnakeField] = new { type = StringType },
                                    [ContributorIdSnakeField] = new { type = StringType },
                                    [AliasField] = new { type = StringType },
                                    ["persona"] = new { type = StringType },
                                    ["mode"] = new { type = StringType },
                                    ["memories"] = new
                                    {
                                        type = "array",
                                        items = new { type = StringType },
                                    },
                                    ["new_memory"] = new { type = StringType },
                                    ["household_id"] = new { type = StringType },
                                },
                                required = new[]
                                {
                                    ChronicleIdSnakeField,
                                    ContributorIdSnakeField,
                                    AliasField,
                                },
                            },
                        },
                    },
                },
                responses = Responses(
                    ("200", "OK"),
                    ("400", "Bad Request"),
                    ("401", UnauthorizedDescription),
                    ("403", ForbiddenDescription),
                    ("422", "Unprocessable Entity"),
                    ("429", "Too Many Requests")
                ),
            },
            [OptionsKey] = new { responses = Responses(("204", NoContentDescription)) },
        };
        paths["/api/uploads"] = new Dictionary<string, object>
        {
            ["post"] = new
            {
                requestBody = new
                {
                    required = true,
                    content = new Dictionary<string, object>
                    {
                        ["multipart/form-data"] = new
                        {
                            schema = new
                            {
                                type = ObjectType,
                                properties = new Dictionary<string, object>
                                {
                                    ["file"] = new { type = StringType, format = "binary" },
                                    ["memory_id"] = new { type = StringType },
                                    [ChronicleIdSnakeField] = new { type = StringType },
                                    [ContributorIdSnakeField] = new { type = StringType },
                                },
                                required = new[] { "file" },
                            },
                        },
                    },
                },
                responses = Responses(
                    ("200", "OK"),
                    ("401", UnauthorizedDescription),
                    ("403", ForbiddenDescription),
                    ("422", "Unprocessable Entity")
                ),
            },
            [OptionsKey] = new { responses = Responses(("204", NoContentDescription)) },
        };
        AddLegacyMemoryOperations(paths);
    }

    private static void AddLegacyMemoryOperations(Dictionary<string, object> paths)
    {
        paths["/api/memories/record"] = new Dictionary<string, object>
        {
            ["post"] = new
            {
                requestBody = new
                {
                    required = true,
                    content = new Dictionary<string, object>
                    {
                        [ApplicationJsonMediaType] = new
                        {
                            schema = new
                            {
                                type = ObjectType,
                                properties = new Dictionary<string, object>
                                {
                                    [ChronicleIdSnakeField] = new { type = StringType },
                                    [ContributorIdSnakeField] = new { type = StringType },
                                    [AliasField] = new { type = StringType },
                                    ["text"] = new { type = StringType },
                                    ["is_private"] = new { type = "boolean" },
                                },
                                required = new[]
                                {
                                    ChronicleIdSnakeField,
                                    ContributorIdSnakeField,
                                    AliasField,
                                    "text",
                                },
                            },
                        },
                    },
                },
                responses = Responses(
                    ("200", "OK"),
                    ("401", UnauthorizedDescription),
                    ("403", ForbiddenDescription),
                    ("422", "Unprocessable Entity")
                ),
            },
            [OptionsKey] = new { responses = Responses(("204", NoContentDescription)) },
        };
        paths["/api/memories/chronicle/{chronicleId}"] = new Dictionary<string, object>
        {
            ["get"] = new
            {
                parameters = new[]
                {
                    new
                    {
                        name = "chronicleId",
                        @in = "path",
                        required = true,
                        schema = new { type = StringType },
                    },
                },
                responses = Responses(("200", "OK"), ("403", ForbiddenDescription)),
            },
            [OptionsKey] = new { responses = Responses(("204", NoContentDescription)) },
        };
    }

    private static string ToKebabCase(string value)
    {
        var builder = new StringBuilder();
        for (var i = 0; i < value.Length; i++)
        {
            var c = value[i];
            if (char.IsUpper(c) && i > 0)
                builder.Append('-');
            builder.Append(char.ToLowerInvariant(c));
        }
        return builder.ToString();
    }

    private static object[] ListParameters() =>
        [
            QueryParameter(HouseholdIdField),
            QueryParameter(ChronicleIdField),
            QueryParameter("contributorId"),
            QueryParameter("includeDeleted"),
            QueryParameter("limit"),
            QueryParameter("offset"),
            QueryParameter("since"),
        ];

    private static object QueryParameter(string name) =>
        new
        {
            name,
            @in = "query",
            schema = new { type = StringType },
        };

    private static object ItemRequestBody(string schemaName) =>
        new
        {
            required = true,
            content = new Dictionary<string, object>
            {
                [ApplicationJsonMediaType] = new
                {
                    schema = new Dictionary<string, string>
                    {
                        ["$ref"] = $"#/components/schemas/{schemaName}",
                    },
                },
            },
        };

    private static Dictionary<string, object> Responses(
        params (string Code, string Description)[] responses
    ) =>
        responses.ToDictionary(
            response => response.Code,
            response => (object)new { description = response.Description },
            StringComparer.Ordinal
        );
}

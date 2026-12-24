using System.Collections.Concurrent;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Logging;

namespace MemoryWell.Core.Agents;

public enum AiUsageKind
{
    Chat,
    Embedding,
    Audio,
}

public sealed record AgentQuota(decimal DailyCostLimit, int DailyRequestLimit);

public sealed class AiQuotaOptions
{
    public decimal DailyCostLimitPerHousehold { get; init; } = 1.00m;
    public int DailyRequestLimitPerHousehold { get; init; } = 500;
    public decimal DefaultAgentDailyCostLimit { get; init; } = 1.00m;
    public int DefaultAgentDailyRequestLimit { get; init; } = 500;
    public decimal EstimatedCallCost { get; init; } = 0.01m;
    public IReadOnlyDictionary<string, AgentQuota> AgentLimits { get; init; } =
        new Dictionary<string, AgentQuota>(StringComparer.OrdinalIgnoreCase);

    public static AiQuotaOptions FromConfiguration(IConfiguration configuration)
    {
        var limits = new Dictionary<string, AgentQuota>(StringComparer.OrdinalIgnoreCase);
        foreach (
            var agent in new[]
            {
                "curator",
                "guardian",
                "prompter",
                "rag",
                "embedding",
                "transcription",
            }
        )
        {
            var costKey = $"AI_DAILY_COST_LIMIT_{agent.ToUpperInvariant()}";
            var requestKey = $"AI_DAILY_REQUEST_LIMIT_{agent.ToUpperInvariant()}";
            var cost = ReadDecimal(configuration, costKey);
            var requests = ReadInt(configuration, requestKey);
            if (cost is not null || requests is not null)
            {
                limits[agent] = new AgentQuota(
                    cost ?? DefaultAgentCost(configuration),
                    requests ?? DefaultAgentRequests(configuration)
                );
            }
        }

        return new AiQuotaOptions
        {
            DailyCostLimitPerHousehold = ReadDecimal(
                configuration,
                "AI_DAILY_COST_LIMIT_PER_HOUSEHOLD"
            ) ?? 1.00m,
            DailyRequestLimitPerHousehold = ReadInt(
                configuration,
                "AI_DAILY_REQUEST_LIMIT_PER_HOUSEHOLD"
            ) ?? 500,
            DefaultAgentDailyCostLimit = DefaultAgentCost(configuration),
            DefaultAgentDailyRequestLimit = DefaultAgentRequests(configuration),
            EstimatedCallCost = ReadDecimal(configuration, "AI_ESTIMATED_CALL_COST") ?? 0.01m,
            AgentLimits = limits,
        };
    }

    private static decimal DefaultAgentCost(IConfiguration configuration) =>
        ReadDecimal(configuration, "AI_DAILY_COST_LIMIT_PER_AGENT") ?? 1.00m;

    private static int DefaultAgentRequests(IConfiguration configuration) =>
        ReadInt(configuration, "AI_DAILY_REQUEST_LIMIT_PER_AGENT") ?? 500;

    private static decimal? ReadDecimal(IConfiguration configuration, string key) =>
        decimal.TryParse(
            configuration[key],
            NumberStyles.Number,
            CultureInfo.InvariantCulture,
            out var value
        )
            ? value
            : null;

    private static int? ReadInt(IConfiguration configuration, string key) =>
        int.TryParse(
            configuration[key],
            NumberStyles.Integer,
            CultureInfo.InvariantCulture,
            out var value
        )
            ? value
            : null;
}

public static class AiPricing
{
    public const string Version = "2026-12";

    private static readonly Dictionary<string, (decimal Input, decimal Output)> ChatPrices = new(
        StringComparer.OrdinalIgnoreCase
    )
    {
        ["gpt-4o-mini"] = (0.15m, 0.60m),
        ["gpt-4o"] = (2.50m, 10.00m),
        ["gpt-4.1-mini"] = (0.40m, 1.60m),
    };

    private static readonly Dictionary<string, decimal> EmbeddingPrices = new(
        StringComparer.OrdinalIgnoreCase
    )
    {
        ["text-embedding-3-small"] = 0.02m,
        ["text-embedding-3-large"] = 0.13m,
    };

    private static readonly Dictionary<string, decimal> AudioPricesPerMinute = new(
        StringComparer.OrdinalIgnoreCase
    )
    {
        ["whisper-1"] = 0.006m,
        ["gpt-4o-transcribe"] = 0.006m,
    };

    public static decimal EstimateChat(string model, long promptTokens, long completionTokens)
    {
        var price = Resolve(ChatPrices, model, (0.15m, 0.60m));
        var cost =
            (promptTokens / 1_000_000m * price.Item1)
            + (completionTokens / 1_000_000m * price.Item2);
        return decimal.Round(cost, 6, MidpointRounding.AwayFromZero);
    }

    public static decimal EstimateEmbedding(string model, long promptTokens)
    {
        var price = Resolve(EmbeddingPrices, model, 0.02m);
        return decimal.Round(promptTokens / 1_000_000m * price, 6, MidpointRounding.AwayFromZero);
    }

    public static decimal EstimateAudio(string model, double audioSeconds)
    {
        if (audioSeconds <= 0)
            return 0m;
        var price = Resolve(AudioPricesPerMinute, model, 0.006m);
        var cost = (decimal)audioSeconds / 60m * price;
        return decimal.Round(cost, 6, MidpointRounding.AwayFromZero);
    }

    public static decimal Estimate(
        AiUsageKind kind,
        string model,
        long promptTokens,
        long completionTokens,
        double audioSeconds
    ) =>
        kind switch
        {
            AiUsageKind.Chat => EstimateChat(model, promptTokens, completionTokens),
            AiUsageKind.Embedding => EstimateEmbedding(model, promptTokens),
            AiUsageKind.Audio => EstimateAudio(model, audioSeconds),
            _ => 0m,
        };

    private static T Resolve<T>(Dictionary<string, T> prices, string model, T fallback)
    {
        if (string.IsNullOrWhiteSpace(model))
            return fallback;
        if (prices.TryGetValue(model, out var exact))
            return exact;
        foreach (var (key, value) in prices)
        {
            if (model.Contains(key, StringComparison.OrdinalIgnoreCase))
                return value;
        }
        return fallback;
    }
}

public static class AiPseudonym
{
    public static string For(string? householdId)
    {
        if (string.IsNullOrWhiteSpace(householdId))
            return "unknown";
        var digest = SHA256.HashData(Encoding.UTF8.GetBytes("memorywell-ai|" + householdId.Trim()));
        return "hh-" + Convert.ToHexString(digest)[..16].ToLowerInvariant();
    }
}

/// <summary>
/// Ambient household/agent context for model calls. Only the pseudonymous
/// household hash is persisted or logged by <see cref="AiUsageTracker"/>.
/// </summary>
public sealed class AiCallContext : IDisposable
{
    private static readonly AsyncLocal<AiCallContext?> CurrentContext = new();
    private readonly AiCallContext? _previous;

    private AiCallContext(string? householdId, string agent)
    {
        HouseholdId = householdId;
        Agent = string.IsNullOrWhiteSpace(agent) ? "unknown" : agent;
        _previous = CurrentContext.Value;
    }

    public string? HouseholdId { get; }
    public string Agent { get; }
    public static AiCallContext? Current => CurrentContext.Value;

    public static IDisposable Begin(string? householdId, string agent)
    {
        var context = new AiCallContext(householdId, agent);
        CurrentContext.Value = context;
        return context;
    }

    public void Dispose()
    {
        if (ReferenceEquals(CurrentContext.Value, this))
            CurrentContext.Value = _previous;
    }
}

public sealed record AiUsageRecord(
    string PricingVersion,
    string HouseholdHash,
    string Agent,
    string Model,
    AiUsageKind Kind,
    long PromptTokens,
    long CompletionTokens,
    long TotalTokens,
    int Requests,
    double AudioSeconds,
    decimal EstimatedCost,
    DateTimeOffset Timestamp
);

public sealed class AiQuotaExceededException(string householdHash, string agent, string limitKind)
    : Exception(
        $"AI usage quota exceeded for household {householdHash} agent {agent} ({limitKind}). Please try again later."
    )
{
    public string HouseholdHash { get; } = householdHash;
    public string Agent { get; } = agent;
    public string LimitKind { get; } = limitKind;
}

public sealed class AiUsageTracker
{
    private sealed class Totals
    {
        public decimal Cost;
        public int Requests;
    }

    private readonly Lock _gate = new();
    private readonly AiQuotaOptions _options;
    private readonly ILogger<AiUsageTracker>? _logger;
    private readonly Func<DateTimeOffset> _now;
    private readonly Dictionary<string, Totals> _household = new(StringComparer.Ordinal);
    private readonly Dictionary<string, Totals> _agent = new(StringComparer.Ordinal);
    private readonly List<AiUsageRecord> _records = [];

    public AiUsageTracker(
        AiQuotaOptions? options = null,
        ILogger<AiUsageTracker>? logger = null,
        Func<DateTimeOffset>? now = null
    )
    {
        _options = options ?? new AiQuotaOptions();
        _logger = logger;
        _now = now ?? (() => DateTimeOffset.UtcNow);
    }

    public AiQuotaOptions Options => _options;

    public AiCallLease BeginCall(
        string? householdId,
        string agent,
        AiUsageKind kind,
        decimal? estimatedCost = null
    )
    {
        var timestamp = _now();
        var day = timestamp.UtcDateTime.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
        var householdHash = AiPseudonym.For(householdId);
        var householdKey = day + "|" + householdHash;
        var agentKey = householdKey + "|" + agent;
        var reserve = estimatedCost ?? _options.EstimatedCallCost;

        lock (_gate)
        {
            var householdTotals = GetOrCreate(_household, householdKey);
            if (
                Exceeds(
                    householdTotals,
                    reserve,
                    _options.DailyCostLimitPerHousehold,
                    _options.DailyRequestLimitPerHousehold
                )
            )
                throw new AiQuotaExceededException(
                    householdHash,
                    agent,
                    householdTotals.Requests >= _options.DailyRequestLimitPerHousehold
                        ? "household-requests"
                        : "household-cost"
                );
            var quota = ResolveAgentQuota(agent);
            var agentTotals = GetOrCreate(_agent, agentKey);
            if (Exceeds(agentTotals, reserve, quota.DailyCostLimit, quota.DailyRequestLimit))
                throw new AiQuotaExceededException(
                    householdHash,
                    agent,
                    agentTotals.Requests >= quota.DailyRequestLimit
                        ? "agent-requests"
                        : "agent-cost"
                );

            householdTotals.Cost += reserve;
            householdTotals.Requests++;
            agentTotals.Cost += reserve;
            agentTotals.Requests++;
            return new AiCallLease(
                this,
                new AiCallState
                {
                    HouseholdKey = householdKey,
                    AgentKey = agentKey,
                    HouseholdHash = householdHash,
                    Agent = agent,
                    Kind = kind,
                    ReservedCost = reserve,
                    Timestamp = timestamp,
                }
            );
        }
    }

    public void RecordUsage(
        string? householdId,
        string agent,
        AiUsageKind kind,
        string model,
        long promptTokens,
        long completionTokens = 0,
        double audioSeconds = 0
    ) =>
        BeginCall(householdId, agent, kind)
            .Complete(model, promptTokens, completionTokens, audioSeconds);

    internal void Complete(
        AiCallLease lease,
        string model,
        long promptTokens,
        long completionTokens,
        double audioSeconds
    )
    {
        var cost = AiPricing.Estimate(
            lease.Kind,
            model,
            promptTokens,
            completionTokens,
            audioSeconds
        );
        lock (_gate)
        {
            if (lease.Completed)
                return;
            lease.Completed = true;
            Adjust(lease.HouseholdKey, lease.AgentKey, cost - lease.ReservedCost);
            var record = new AiUsageRecord(
                AiPricing.Version,
                lease.HouseholdHash,
                lease.Agent,
                model,
                lease.Kind,
                promptTokens,
                completionTokens,
                promptTokens + completionTokens,
                1,
                audioSeconds,
                cost,
                lease.Timestamp
            );
            _records.Add(record);
            if (_logger?.IsEnabled(LogLevel.Information) == true)
            {
                _logger.LogInformation(
                    "AI usage pricing={PricingVersion} household={HouseholdHash} agent={Agent} model={Model} kind={Kind} requests={Requests} promptTokens={PromptTokens} completionTokens={CompletionTokens} audioSeconds={AudioSeconds} cost={EstimatedCost}",
                    record.PricingVersion,
                    record.HouseholdHash,
                    record.Agent,
                    record.Model,
                    record.Kind,
                    record.Requests,
                    record.PromptTokens,
                    record.CompletionTokens,
                    record.AudioSeconds,
                    record.EstimatedCost
                );
            }
        }
    }

    internal void Release(AiCallLease lease)
    {
        lock (_gate)
        {
            if (lease.Completed)
                return;
            lease.Completed = true;
            Adjust(lease.HouseholdKey, lease.AgentKey, -lease.ReservedCost);
        }
    }

    public IReadOnlyList<AiUsageRecord> GetRecords()
    {
        lock (_gate)
        {
            return _records.ToArray();
        }
    }

    private void Adjust(string householdKey, string agentKey, decimal delta)
    {
        if (_household.TryGetValue(householdKey, out var household))
            household.Cost += delta;
        if (_agent.TryGetValue(agentKey, out var agent))
            agent.Cost += delta;
    }

    private AgentQuota ResolveAgentQuota(string agent) =>
        _options.AgentLimits.TryGetValue(agent, out var quota)
            ? quota
            : new AgentQuota(
                _options.DefaultAgentDailyCostLimit,
                _options.DefaultAgentDailyRequestLimit
            );

    private static Totals GetOrCreate(Dictionary<string, Totals> totals, string key)
    {
        if (!totals.TryGetValue(key, out var value))
        {
            value = new Totals();
            totals[key] = value;
        }
        return value;
    }

    private static bool Exceeds(Totals totals, decimal reserve, decimal costLimit, int requestLimit)
    {
        var costExceeded = costLimit > 0 && totals.Cost + reserve > costLimit;
        var requestsExceeded = requestLimit > 0 && totals.Requests >= requestLimit;
        return costExceeded || requestsExceeded;
    }
}

internal sealed class AiCallState
{
    public required string HouseholdKey { get; init; }
    public required string AgentKey { get; init; }
    public required string HouseholdHash { get; init; }
    public required string Agent { get; init; }
    public required AiUsageKind Kind { get; init; }
    public required decimal ReservedCost { get; init; }
    public required DateTimeOffset Timestamp { get; init; }
}

public sealed class AiCallLease : IDisposable
{
    private readonly AiUsageTracker _tracker;
    private readonly AiCallState _state;

    internal AiCallLease(AiUsageTracker tracker, AiCallState state)
    {
        _tracker = tracker;
        _state = state;
    }

    internal bool Completed { get; set; }
    internal string HouseholdKey => _state.HouseholdKey;
    internal string AgentKey => _state.AgentKey;
    internal string HouseholdHash => _state.HouseholdHash;
    internal string Agent => _state.Agent;
    internal AiUsageKind Kind => _state.Kind;
    internal decimal ReservedCost => _state.ReservedCost;
    internal DateTimeOffset Timestamp => _state.Timestamp;

    public void Complete(
        string model,
        long promptTokens,
        long completionTokens = 0,
        double audioSeconds = 0
    ) => _tracker.Complete(this, model, promptTokens, completionTokens, audioSeconds);

    public void Dispose() => _tracker.Release(this);
}

/// <summary>
/// Content/model-version keyed embedding cache. Keys hash stable scoped content
/// so no raw memory text is stored in the key space and different households
/// do not share cache entries. Failed calls are evicted for retry.
/// </summary>
public sealed class CachingEmbeddingClient(
    IEmbeddingClient inner,
    string modelVersion,
    int maxEntries = 1024
) : IEmbeddingClient
{
    private readonly ConcurrentDictionary<string, Lazy<Task<IReadOnlyList<float>>>> _cache = new(
        StringComparer.Ordinal
    );
    private readonly Lock _gate = new();

    public async Task<IReadOnlyList<float>> GenerateEmbeddingAsync(
        string text,
        CancellationToken cancellationToken = default
    )
    {
        var key = CacheKey(modelVersion, AiCallContext.Current?.HouseholdId, text);
        Lazy<Task<IReadOnlyList<float>>>? entry;
        lock (_gate)
        {
            if (_cache.Count >= maxEntries && !_cache.ContainsKey(key))
                _cache.Clear();
            entry = _cache.GetOrAdd(key, cacheKey => new Lazy<Task<IReadOnlyList<float>>>(
                () => GenerateAsync(cacheKey, text, CancellationToken.None),
                LazyThreadSafetyMode.ExecutionAndPublication
            ));
        }

        return (await entry.Value.WaitAsync(cancellationToken)).ToArray();
    }

    public int Count => _cache.Count;

    private async Task<IReadOnlyList<float>> GenerateAsync(
        string key,
        string text,
        CancellationToken cancellationToken
    )
    {
        try
        {
            var embedding = await inner.GenerateEmbeddingAsync(text, cancellationToken);
            return embedding.ToArray();
        }
        catch
        {
            _cache.TryRemove(key, out _);
            throw;
        }
    }

    internal static string CacheKey(string modelVersion, string? householdId, string content)
    {
        var contentHash = Convert
            .ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(content)))
            .ToLowerInvariant();
        return modelVersion + "|" + AiPseudonym.For(householdId) + "|" + contentHash;
    }
}

/// <summary>
/// Reuses successful transcription results for retries with the same content
/// hash and model version, deduplicating concurrent runs.
/// </summary>
public sealed class TranscriptionResultCache
{
    private readonly ConcurrentDictionary<string, Lazy<Task<string>>> _cache = new(
        StringComparer.Ordinal
    );
    private readonly Lock _gate = new();
    private readonly int _maxEntries;

    public TranscriptionResultCache(int maxEntries = 1024)
    {
        _maxEntries = maxEntries;
    }

    public async Task<string> GetOrAddAsync(
        string contentHash,
        string modelVersion,
        Func<CancellationToken, Task<string>> factory,
        CancellationToken cancellationToken = default
    )
    {
        var key =
            modelVersion
            + "|"
            + AiPseudonym.For(AiCallContext.Current?.HouseholdId)
            + "|"
            + contentHash;
        Lazy<Task<string>>? entry;
        lock (_gate)
        {
            if (_cache.Count >= _maxEntries && !_cache.ContainsKey(key))
                _cache.Clear();
            entry = _cache.GetOrAdd(key, cacheKey => new Lazy<Task<string>>(
                () => RunAsync(cacheKey, factory, CancellationToken.None),
                LazyThreadSafetyMode.ExecutionAndPublication
            ));
        }
        return await entry.Value.WaitAsync(cancellationToken);
    }

    public int Count => _cache.Count;

    private async Task<string> RunAsync(
        string key,
        Func<CancellationToken, Task<string>> factory,
        CancellationToken cancellationToken
    )
    {
        try
        {
            return await factory(cancellationToken);
        }
        catch
        {
            _cache.TryRemove(key, out _);
            throw;
        }
    }
}

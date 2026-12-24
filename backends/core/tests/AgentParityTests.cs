using System.Data.Common;
using MemoryWell.Core.Agents;
using MemoryWell.Core.Persistence;

namespace MemoryWell.Core.Tests;

public sealed class AgentParityTests
{
    [Fact]
    public void PromptBuilderIncludesAliasMemoriesAndFallback()
    {
        var messages = Prompter.BuildPrompt(
            new PromptContext("c1", "u1", "Nana", Memories: ["First steps"])
        );

        Assert.Equal(2, messages.Count);
        Assert.Equal("system", messages[0].Role);
        Assert.Contains("Nana", messages[1].Content);
        Assert.Contains("First steps", messages[1].Content);

        var empty = Prompter.BuildPrompt(new PromptContext("c1", "u1", "Nana"));
        Assert.Contains("(none)", empty[1].Content);
    }

    [Fact]
    public void FollowUpPromptUsesNewMemory()
    {
        var messages = Prompter.BuildPrompt(
            new PromptContext(
                "c1",
                "u1",
                "Nana",
                Persona: "curious-learner",
                Mode: "followup",
                NewMemory: "We went to the lake."
            )
        );

        Assert.Contains("We went to the lake.", messages[1].Content);
        Assert.Contains("digs into a detail", messages[1].Content);
    }

    [Fact]
    public void PromptAliasFallsBackToStringWhenAliasMapHasUnsupportedShape()
    {
        var contributor = new Dictionary<string, object?> { ["displayAlias"] = 42 };

        Assert.Equal("Contributor", Prompter.GetAlias(contributor, "c1"));
    }

    [Fact]
    public void PromptHelpersPreserveAliasesAndCadenceRules()
    {
        var contributor = new Dictionary<string, object?>
        {
            ["displayAlias"] = new Dictionary<string, string> { ["c1"] = "Nana" },
        };
        var now = new DateTimeOffset(2026, 3, 15, 0, 0, 0, TimeSpan.Zero);

        Assert.Equal("Nana", Prompter.GetAlias(contributor, "c1"));
        Assert.Equal("Nana", Prompter.SnapshotAlias("Nana"));
        Assert.False(Prompter.IsDue("none", null, now));
        Assert.False(Prompter.IsDue("special-occasions", null, now));
        Assert.True(Prompter.IsDue("weekly", null, now));
        Assert.True(Prompter.IsDue("monthly", now.AddMonths(-1), now));
        Assert.False(Prompter.IsDue("monthly", now.AddDays(-10), now));
    }

    [Fact]
    public async Task InMemoryMemoryStoreUpsertsByIdAndFiltersByChronicle()
    {
        var store = new InMemoryMemoryStore();
        var memory = new MemoryDocument
        {
            Id = "m1",
            ChronicleId = "c1",
            ContributorId = "u1",
            Text = "text",
            Body = "text",
            CreatedAt = DateTimeOffset.UtcNow,
        };

        await store.UpsertAsync(memory);
        await store.UpsertAsync(
            new MemoryDocument
            {
                Id = "m1",
                ChronicleId = "c1",
                ContributorId = "u1",
                Text = "updated",
                Body = "updated",
                CreatedAt = memory.CreatedAt,
            }
        );

        var listed = await store.ListAsync("c1");
        Assert.Single(listed);
        Assert.Equal("updated", listed[0].Text);
        Assert.Empty(await store.ListAsync("other"));
    }

    [Fact]
    public void GuardianThresholdsAndAliasValidationMatchPythonBehavior()
    {
        var flagged = new GuardianScore(Safety: 0.7);
        var clean = new GuardianScore();

        Assert.True(flagged.Flagged);
        Assert.False(clean.Flagged);
        Assert.Equal((true, "ok"), Guardian.ValidateAlias("Nana", new HashSet<string>()));
        Assert.Equal((false, "empty"), Guardian.ValidateAlias(" ", new HashSet<string>()));
        Assert.Equal(
            (false, "not-unique"),
            Guardian.ValidateAlias("Nana", new HashSet<string> { "Nana" })
        );
        Assert.Equal(
            (false, "too-long"),
            Guardian.ValidateAlias(new string('x', 41), new HashSet<string>())
        );
        Assert.Equal("memory.flagged", Guardian.EmitMemoryFlagged("id", flagged).EventType);
        Assert.Equal("alias.updated", Guardian.ApplyAlias("u1", "Nana").EventType);
    }

    [Fact]
    public void RagHelpersKeepMetadataFilterAndVectorFormatting()
    {
        Assert.Equal(
            new Dictionary<string, string> { ["chronicle_id"] = "c1", ["contributor_id"] = "u1" },
            Rag.BuildFilter("c1", "u1")
        );
        Assert.Equal("[0.1,0.2]", Rag.ToPgVector([0.1f, 0.2f]));
    }

    [Fact]
    public async Task CuratorAndGuardianUseTheInjectedChatCompletionClient()
    {
        var client = new StubChatCompletionClient();

        var metadata = await Curator.ExtractMetadataAsync("a memory", client);
        var score = await Guardian.ScoreAsync("a memory", client);

        Assert.Equal("family", metadata["topic"]?.ToString());
        Assert.False(score.Flagged);
    }
}

public sealed class StubChatCompletionClient : MemoryWell.Core.Agents.IChatCompletionClient
{
    public Task<string> CompleteAsync(
        IReadOnlyList<MemoryWell.Core.Agents.ChatMessage> messages,
        bool jsonObject,
        CancellationToken cancellationToken = default
    ) =>
        Task.FromResult(
            jsonObject
                ? messages.Count > 0
                && messages[0].Content.Contains("score", StringComparison.OrdinalIgnoreCase)
                    ? """{"safety":0,"sensitivity":0,"quality":1,"duplicate":0,"reasons":[]}"""
                    : """{"topic":"family","milestone":null,"date":null,"aliasChangeRequested":false,"requestedAlias":null}"""
                : "How are you?"
        );
}

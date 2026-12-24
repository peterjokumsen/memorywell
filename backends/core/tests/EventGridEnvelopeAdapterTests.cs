using System.Text;
using System.Text.Json;
using MemoryWell.Core.Events;

namespace MemoryWell.Core.Tests;

public sealed class EventGridEnvelopeAdapterTests
{
    private static readonly string[] Tags = ["a", "b"];

    private static string EventJson(string id, string eventType, string subject, object data) =>
        JsonSerializer.Serialize(
            new
            {
                id,
                eventType,
                subject,
                data,
            }
        );

    [Fact]
    public void AdaptsSingleEventAndFlattensDomainData()
    {
        var message = EventJson(
            "evt-1",
            "memory.recorded",
            "memories/m1",
            new
            {
                memory_id = "m1",
                count = 42,
                ratio = 0.5,
                active = true,
                disabled = false,
                empty = (string?)null,
                tags = Tags,
                nested = new { kind = "value" },
            }
        );

        var envelope = Assert.Single(
            EventGridEnvelopeAdapter.AdaptMessage(message, "memory.recorded")
        );

        Assert.Equal("evt-1", envelope.Id);
        Assert.Equal("memory.recorded", envelope.EventType);
        Assert.Equal("memories/m1", envelope.Subject);
        using var flattened = JsonDocument.Parse(envelope.FlattenedPayloadJson);
        var root = flattened.RootElement;
        Assert.Equal("evt-1", root.GetProperty("event_id").GetString());
        Assert.Equal("memory.recorded", root.GetProperty("event_type").GetString());
        Assert.Equal("memories/m1", root.GetProperty("subject").GetString());
        Assert.Equal("m1", root.GetProperty("memory_id").GetString());
        Assert.Equal(42, root.GetProperty("count").GetInt32());
        Assert.Equal(0.5, root.GetProperty("ratio").GetDouble());
        Assert.True(root.GetProperty("active").GetBoolean());
        Assert.False(root.GetProperty("disabled").GetBoolean());
        Assert.Equal(JsonValueKind.Null, root.GetProperty("empty").ValueKind);
        Assert.Equal(
            Tags,
            root.GetProperty("tags").EnumerateArray().Select(item => item.GetString()!).ToArray()
        );
        Assert.Equal("value", root.GetProperty("nested").GetProperty("kind").GetString());
    }

    [Fact]
    public void AdaptsArraysAndBase64EncodedQueueMessages()
    {
        var batch =
            "["
            + EventJson("evt-1", "memory.recorded", "memories/1", new { memory_id = "m1" })
            + ","
            + EventJson("evt-2", "memory.recorded", "memories/2", new { memory_id = "m2" })
            + "]";

        var encoded = Convert.ToBase64String(Encoding.UTF8.GetBytes(batch));
        var envelopes = EventGridEnvelopeAdapter.AdaptMessage(encoded, "memory.recorded");

        Assert.Equal(["evt-1", "evt-2"], envelopes.Select(item => item.Id).ToArray());
        Assert.Equal(
            ["m1", "m2"],
            envelopes.Select(item => item.Data.GetProperty("memory_id").GetString()!).ToArray()
        );
    }

    [Theory]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("not-json")]
    [InlineData("[]")]
    [InlineData("{}")]
    [InlineData("""{"id":"evt-1","eventType":"memory.recorded","subject":"s"}""")]
    [InlineData(
        """{"id":"evt-1","eventType":"memory.recorded","subject":"s","data":"not-object"}"""
    )]
    [InlineData("""{"eventType":"memory.recorded","subject":"s","data":{}}""")]
    [InlineData("""{"id":"evt-1","subject":"s","data":{}}""")]
    [InlineData("""{"id":"evt-1","eventType":"unknown.type","subject":"s","data":{}}""")]
    [InlineData("""{"id":"evt-1","eventType":"memory.flagged","subject":"s","data":{}}""")]
    public void RejectsEmptyMalformedUnknownOrMismatchedMessages(string message)
    {
        Assert.Throws<InvalidOperationException>(() =>
            EventGridEnvelopeAdapter.AdaptMessage(message, "memory.recorded")
        );
    }

    [Fact]
    public void RejectsOversizedMessagesWithoutTruncation()
    {
        var message = EventJson(
            "evt-1",
            "memory.recorded",
            "memories/m1",
            new
            {
                memory_id = "m1",
                body = new string('x', EventGridEnvelopeAdapter.MaxMessageBytes),
            }
        );

        var exception = Assert.Throws<InvalidOperationException>(() =>
            EventGridEnvelopeAdapter.AdaptMessage(message, "memory.recorded")
        );
        Assert.Contains("Storage Queue limit", exception.Message, StringComparison.Ordinal);
    }

    [Theory]
    [InlineData("cadence", """{"chronicle_id":"c1","contributor_id":"u1"}""", "prompt:c1:u1")]
    [InlineData("transcription", """{"memory_id":"m1"}""", "transcription:m1")]
    [InlineData("memory-writer", """{"memory_id":"m1"}""", "memory:m1")]
    [InlineData("memory-digest", """{"chronicle_id":"c1"}""", "digest:c1")]
    [InlineData("guardian-review", """{"memory_id":"m1"}""", "guardian:m1")]
    [InlineData("owner-review", """{"flag_id":"f1","memory_id":"m1"}""", "flag:f1")]
    [InlineData(
        "alias-requested",
        """{"memory_id":"m1","requested_alias":"Nana"}""",
        "alias-request:m1:Nana"
    )]
    [InlineData(
        "alias-updated",
        """{"contributor_id":"u1","chronicle_id":"c1","display_alias":"Nana"}""",
        "alias-update:u1:c1:Nana"
    )]
    public void ResolvesStableBusinessKeysPerConsumer(
        string consumer,
        string dataJson,
        string expectedKey
    )
    {
        var message = EventJson(
            "evt-1",
            "memory.recorded",
            "memories/m1",
            JsonSerializer.Deserialize<JsonElement>(dataJson)
        );
        var envelope = Assert.Single(
            EventGridEnvelopeAdapter.AdaptMessage(message, "memory.recorded")
        );

        Assert.Equal(expectedKey, EventGridEnvelopeAdapter.BusinessKey(consumer, envelope));
    }

    [Fact]
    public void BusinessKeyFallsBackToEventIdForUnknownOrSparseConsumerData()
    {
        var message = EventJson("evt-sparse", "memory.recorded", "", new { });
        var envelope = Assert.Single(
            EventGridEnvelopeAdapter.AdaptMessage(message, "memory.recorded")
        );

        Assert.Equal("evt-sparse", EventGridEnvelopeAdapter.BusinessKey("unknown", envelope));
        Assert.Equal("memory:", EventGridEnvelopeAdapter.BusinessKey("memory-writer", envelope));
    }
}

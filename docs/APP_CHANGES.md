# App changes: one ring per subject (Android / Kotlin)

> This is a **sketch**. The backend is finished, but the app code (`StoriesScreen.kt` and the
> Firestore model classes) was not available when this was written, so adapt names and types
> to your project. Share those two files and the sketch can be turned into exact edits.

## Why the rings showed "Space, Space"

The old day document had 5 facts and the app drew **one ring per fact**, labelled with that
fact's subject. Two space facts meant two "Space" rings, and subjects with no fact that day
(Polity, History, Geography ...) had no ring at all.

## What the backend now gives you

`science_facts/{YYYY-MM-DD}` contains:

- `subjects[]`: exactly one entry per ring: `name`, `emoji`, `order`, `count`, `cover_url`, `cover_color`
- `facts[]`: ~27 stories, already grouped by subject; each has `subject` and `subject_order`

So the app does **not** need to group anything itself: draw rings from `subjects`, and when a ring
is tapped, play the facts whose `subject == ring.name` ordered by `subject_order`.

## 1. Models

```kotlin
data class StoryRing(
    val name: String,
    val emoji: String,
    val order: Int,
    val count: Int,
    val coverUrl: String?,
    val coverColor: String?,
)

data class ScienceFact(
    val id: String,
    val order: Int,
    val subjectOrder: Int,
    val title: String,
    val fact: String,
    val whyItMatters: String,
    val subject: String,
    val examTags: List<String>,
    val sourceName: String,
    val sourceUrl: String,
    val imageUrl: String?,
    val imageCredit: String?,
)
```

## 2. Parse the day document (with a fallback for old days)

```kotlin
private val LEGACY = mapOf("Physics" to "Science", "Chemistry" to "Science", "Health" to "Biology")

@Suppress("UNCHECKED_CAST")
fun DocumentSnapshot.toScienceDay(): Pair<List<StoryRing>, List<ScienceFact>> {
    val facts = (get("facts") as? List<Map<String, Any?>> ?: emptyList()).map { m ->
        val subject = (m["subject"] as? String ?: "Science").let { LEGACY[it] ?: it }
        val image = m["image"] as? Map<String, Any?>
        ScienceFact(
            id = m["id"] as? String ?: "",
            order = (m["order"] as? Long)?.toInt() ?: 0,
            subjectOrder = (m["subject_order"] as? Long)?.toInt() ?: 0,
            title = m["title"] as? String ?: "",
            fact = m["fact"] as? String ?: "",
            whyItMatters = m["why_it_matters"] as? String ?: "",
            subject = subject,
            examTags = m["exam_tags"] as? List<String> ?: emptyList(),
            sourceName = m["source_name"] as? String ?: "",
            sourceUrl = m["source_url"] as? String ?: "",
            imageUrl = image?.get("url") as? String,
            imageCredit = image?.get("credit_name") as? String,
        )
    }

    val rings = (get("subjects") as? List<Map<String, Any?>>)?.map { m ->
        StoryRing(
            name = m["name"] as String,
            emoji = m["emoji"] as? String ?: "",
            order = (m["order"] as? Long)?.toInt() ?: 99,
            count = (m["count"] as? Long)?.toInt() ?: 0,
            coverUrl = m["cover_url"] as? String,
            coverColor = m["cover_color"] as? String,
        )
    } ?: facts.groupBy { it.subject }.map { (name, list) ->      // old documents: build rings ourselves
        StoryRing(name, "", 99, list.size, list.firstNotNullOfOrNull { it.imageUrl }, null)
    }

    return rings.sortedBy { it.order } to facts
}
```

## 3. Draw the ring row and open one subject

```kotlin
// ViewModel
val factsBySubject: Map<String, List<ScienceFact>> =
    facts.groupBy { it.subject }.mapValues { (_, v) -> v.sortedBy { it.subjectOrder } }

// Ring row: one item per StoryRing, never one per fact
LazyRow {
    items(rings, key = { it.name }) { ring ->
        StoryRingItem(
            label = ring.name,
            emoji = ring.emoji,
            imageUrl = ring.coverUrl,
            onClick = { openStories(factsBySubject[ring.name].orEmpty()) },   // plays all stories of that subject
        )
    }
}
```

The story player already moves through a list of facts, so `openStories(list)` is the same call
you make today, just with that subject's list instead of all facts.

## 4. Smaller fixes seen in the screenshot

- The label "Environmen" is cut off: give the label `maxLines = 1`, `overflow = TextOverflow.Ellipsis`
  and a slightly smaller font, or a wider item (about 76 dp).
- Show "Source: Wikipedia" (with the `source_url` link) on stories where `sourceName == "Wikipedia"`.
- Show the Pexels credit (`imageCredit`) in a small caption on the story image.
- Pick the document by IST date: `LocalDate.now(ZoneId.of("Asia/Kolkata"))`. At 00:00 IST the job needs a few
  minutes, so if today's document is missing, fall back to the newest earlier one (as the README describes).

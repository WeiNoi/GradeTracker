package ru.schoolmarks.mobile

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.text.Html
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.net.URI
import java.security.MessageDigest
import java.text.SimpleDateFormat
import java.util.Locale
import java.util.TimeZone
import kotlin.math.abs

internal data class GradeItem(
    val key: String,
    val value: Double,
    val secondValue: Double?,
    val weight: Double?,
    val subject: String,
    val date: String,
    val period: String,
    val workType: String,
    val workKind: String,
    val scale: String,
    val topic: String
)

internal data class AttachmentItem(val name: String, val url: String, val mime: String = "")

internal data class HomeworkItem(
    val key: String,
    val subject: String,
    val title: String,
    val description: String,
    val dueDate: String,
    val lessonDate: String,
    val issueDate: String,
    val status: String,
    val attachments: List<AttachmentItem>,
    val sourceIds: List<String> = emptyList(),
    val materialRefs: List<String> = emptyList()
)

internal class TrackerStore(context: Context) : SQLiteOpenHelper(context, "school_marks_android.db", null, 2) {
    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("""CREATE TABLE grades (
            local_key TEXT PRIMARY KEY NOT NULL, grade REAL NOT NULL, second_grade REAL, weight REAL,
            subject TEXT NOT NULL, mark_date TEXT, period TEXT, work_type TEXT, work_kind TEXT,
            scale TEXT, topic TEXT
        )""".trimIndent())
        db.execSQL("""CREATE TABLE homework (
            local_key TEXT PRIMARY KEY NOT NULL, subject TEXT NOT NULL, title TEXT, description TEXT,
            due_date TEXT, lesson_date TEXT, issue_date TEXT, status TEXT, attachments_json TEXT
        )""".trimIndent())
        db.execSQL("CREATE INDEX idx_grades_date ON grades(mark_date DESC)")
        db.execSQL("CREATE INDEX idx_grades_subject ON grades(subject)")
        db.execSQL("CREATE INDEX idx_homework_due ON homework(due_date)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        // Version 2 keeps the schema but changes refresh semantics to an atomic
        // grades + homework snapshot. No user data migration is required.
    }

    /**
     * Replace the active diary snapshot as one SQLite transaction. A successful
     * refresh is all-or-nothing: grades and homework from different accounts can
     * never be mixed. Invalid rows are rejected before DELETE; an explicitly
     * recognized empty marks table is a valid snapshot for an account with no grades.
     */
    @Synchronized fun replaceSnapshot(grades: List<GradeItem>, homework: List<HomeworkItem>): Boolean {
        if (grades.any { !it.value.isFinite() || it.value < 0.0 || it.value > 100.0 || it.subject.isBlank() }) return false
        val db = writableDatabase
        db.beginTransaction()
        return try {
            db.delete("grades", null, null)
            db.delete("homework", null, null)
            insertGrades(db, grades, replace = false)
            insertHomework(db, homework, replace = false)
            val gradeCount = db.rawQuery("SELECT COUNT(*) FROM grades", null).use { c -> if (c.moveToFirst()) c.getInt(0) else 0 }
            val homeworkCount = db.rawQuery("SELECT COUNT(*) FROM homework", null).use { c -> if (c.moveToFirst()) c.getInt(0) else 0 }
            if (gradeCount != grades.size || homeworkCount != homework.size) return false
            db.setTransactionSuccessful()
            true
        } catch (_: Exception) {
            false
        } finally { db.endTransaction() }
    }

    @Synchronized fun mergeImported(grades: List<GradeItem>, homework: List<HomeworkItem>): Pair<Int, Int> {
        val db = writableDatabase
        db.beginTransaction()
        return try {
            val gradeCount = insertGrades(db, grades, replace = true)
            val homeworkCount = insertHomework(db, homework, replace = true)
            db.setTransactionSuccessful()
            gradeCount to homeworkCount
        } finally { db.endTransaction() }
    }

    private fun insertGrades(db: SQLiteDatabase, items: List<GradeItem>, replace: Boolean): Int {
        var count = 0
        items.forEach { item ->
            val values = ContentValues().apply {
                put("local_key", item.key); put("grade", item.value)
                putNullable("second_grade", item.secondValue); putNullable("weight", item.weight)
                put("subject", item.subject); put("mark_date", item.date); put("period", item.period)
                put("work_type", item.workType); put("work_kind", item.workKind)
                put("scale", item.scale); put("topic", item.topic)
            }
            val result = if (replace) db.insertWithOnConflict("grades", null, values, SQLiteDatabase.CONFLICT_REPLACE)
                else db.insertOrThrow("grades", null, values)
            if (result != -1L) count++
        }
        return count
    }

    private fun insertHomework(db: SQLiteDatabase, items: List<HomeworkItem>, replace: Boolean): Int {
        var count = 0
        items.forEach { item ->
            val arr = JSONArray()
            item.attachments.forEach { a -> arr.put(JSONObject().put("name", a.name).put("url", a.url).put("mime", a.mime)) }
            val values = ContentValues().apply {
                put("local_key", item.key); put("subject", item.subject); put("title", item.title)
                put("description", item.description); put("due_date", item.dueDate)
                put("lesson_date", item.lessonDate); put("issue_date", item.issueDate)
                put("status", item.status); put("attachments_json", arr.toString())
            }
            val result = if (replace) db.insertWithOnConflict("homework", null, values, SQLiteDatabase.CONFLICT_REPLACE)
                else db.insertOrThrow("homework", null, values)
            if (result != -1L) count++
        }
        return count
    }

    @Synchronized fun grades(): List<GradeItem> {
        val out = mutableListOf<GradeItem>()
        readableDatabase.rawQuery("SELECT * FROM grades ORDER BY mark_date DESC, subject COLLATE NOCASE", null).use { c ->
            while (c.moveToNext()) out += GradeItem(
                c.getString(c.getColumnIndexOrThrow("local_key")), c.getDouble(c.getColumnIndexOrThrow("grade")),
                c.nullableDouble("second_grade"), c.nullableDouble("weight"),
                c.getString(c.getColumnIndexOrThrow("subject")) ?: "Предмет не указан",
                c.getString(c.getColumnIndexOrThrow("mark_date")) ?: "",
                c.getString(c.getColumnIndexOrThrow("period")) ?: "Не указан",
                c.getString(c.getColumnIndexOrThrow("work_type")) ?: "",
                c.getString(c.getColumnIndexOrThrow("work_kind")) ?: "",
                c.getString(c.getColumnIndexOrThrow("scale")) ?: "",
                c.getString(c.getColumnIndexOrThrow("topic")) ?: ""
            )
        }
        return out
    }

    @Synchronized fun homeworks(): List<HomeworkItem> {
        val out = mutableListOf<HomeworkItem>()
        readableDatabase.rawQuery("SELECT * FROM homework ORDER BY CASE WHEN due_date='' THEN 1 ELSE 0 END, due_date", null).use { c ->
            while (c.moveToNext()) {
                val attachments = mutableListOf<AttachmentItem>()
                runCatching {
                    val arr = JSONArray(c.getString(c.getColumnIndexOrThrow("attachments_json")) ?: "[]")
                    for (i in 0 until arr.length()) {
                        val a = arr.optJSONObject(i) ?: continue
                        attachments += AttachmentItem(a.optString("name"), a.optString("url"), a.optString("mime"))
                    }
                }
                out += HomeworkItem(
                    c.getString(c.getColumnIndexOrThrow("local_key")),
                    c.getString(c.getColumnIndexOrThrow("subject")) ?: "Предмет не указан",
                    c.getString(c.getColumnIndexOrThrow("title")) ?: "Домашнее задание",
                    c.getString(c.getColumnIndexOrThrow("description")) ?: "",
                    c.getString(c.getColumnIndexOrThrow("due_date")) ?: "",
                    c.getString(c.getColumnIndexOrThrow("lesson_date")) ?: "",
                    c.getString(c.getColumnIndexOrThrow("issue_date")) ?: "",
                    c.getString(c.getColumnIndexOrThrow("status")) ?: "", attachments
                )
            }
        }
        return out
    }

    @Synchronized fun clearAll() {
        writableDatabase.apply { delete("grades", null, null); delete("homework", null, null) }
    }

    fun dashboardJson(status: String = "", updatedAt: String = "—") : JSONObject {
        val grades = grades(); val homework = homeworks()
        val gradeArray = JSONArray()
        grades.forEach { g -> gradeArray.put(JSONObject()
            .put("key", g.key).put("value", g.value).put("secondValue", g.secondValue ?: JSONObject.NULL)
            .put("weight", g.weight ?: JSONObject.NULL).put("subject", g.subject).put("date", g.date)
            .put("period", g.period).put("workType", g.workType).put("workKind", g.workKind)
            .put("scale", g.scale).put("topic", g.topic)) }
        val hwArray = JSONArray()
        homework.forEach { h ->
            val files = JSONArray(); h.attachments.forEach { a -> files.put(JSONObject().put("name", a.name).put("url", a.url).put("mime", a.mime)) }
            hwArray.put(JSONObject().put("key", h.key).put("subject", h.subject).put("title", h.title)
                .put("description", h.description).put("dueDate", h.dueDate).put("lessonDate", h.lessonDate)
                .put("issueDate", h.issueDate).put("status", h.status).put("attachments", files))
        }
        val vals = grades.map { it.value }
        val weighted = grades.filter { (it.weight ?: 0.0) > 0.0 }
        val weightedAvg = if (weighted.isNotEmpty()) weighted.sumOf { it.value * (it.weight ?: 0.0) } / weighted.sumOf { it.weight ?: 0.0 } else null
        val plain = vals.takeIf { it.isNotEmpty() }?.average()
        val bySubject = grades.groupBy { it.subject }.map { (subject, list) ->
            val usable = list.filter { (it.weight ?: 0.0) > 0.0 }
            val weightSum = usable.sumOf { it.weight ?: 0.0 }
            val weightedAverage = if (weightSum > 0.0) usable.sumOf { it.value * (it.weight ?: 0.0) } / weightSum else null
            val plainAverage = list.map { it.value }.takeIf { it.isNotEmpty() }?.average()
            JSONObject().put("subject", subject)
                .put("average", weightedAverage ?: JSONObject.NULL)
                .put("weighted", weightedAverage ?: JSONObject.NULL)
                .put("plain", plainAverage ?: JSONObject.NULL)
                .put("weightedCount", usable.size).put("weightSum", weightSum)
                .put("count", list.size)
        }.sortedWith(compareBy<JSONObject> { it.isNull("weighted") }
            .thenByDescending { if (it.isNull("weighted")) 0.0 else it.optDouble("weighted") }
            .thenBy { it.optString("subject").lowercase(Locale.ROOT) })
        val subjectAverages = bySubject.filterNot { it.isNull("weighted") }.map { it.optDouble("weighted") }
        val meanBySubject = subjectAverages.takeIf { it.isNotEmpty() }?.average()
        val subjectArray = JSONArray(); bySubject.forEach { subjectArray.put(it) }
        return JSONObject().put("grades", gradeArray).put("homework", hwArray)
            .put("stats", JSONObject().put("count", grades.size).put("weighted", weightedAvg ?: JSONObject.NULL)
                .put("plain", plain ?: JSONObject.NULL).put("meanSubject", meanBySubject ?: JSONObject.NULL)
                .put("weightedCount", weighted.size).put("weightSum", weighted.sumOf { it.weight ?: 0.0 })
                .put("subjects", subjectArray))
            .put("status", status).put("updatedAt", updatedAt)
    }

    private fun ContentValues.putNullable(key: String, value: Double?) { if (value == null) putNull(key) else put(key, value) }
}

private fun android.database.Cursor.nullableDouble(column: String): Double? {
    val i = getColumnIndexOrThrow(column)
    return if (isNull(i)) null else getDouble(i)
}

internal object PortalParser {
    private val markFields = setOf("mark_value1", "mark_value2", "weight", "subject_name", "mark_date", "create_datetime", "send_datetime", "period_id", "period_name", "period_description", "work_type_description", "work_type_code", "work_kind", "work_name", "topic", "topic_name", "theme", "theme_name", "lesson_topic", "work_topic", "lesson_name", "lesson_title", "topic_description", "scale_description", "scale_code")
    private val homeworkDateKeys = setOf("plan_ready_date", "due_date", "deadline", "issue_date", "assigned_date", "lesson_date", "date")
    private val attachmentUrlKeys = setOf(
        "download_url", "downloadurl", "file_url", "fileurl", "url", "uri", "href", "link",
        "download", "download_link", "downloadlink", "link_url", "content_url", "contenturl",
        "provider_url", "material_url", "material_link", "file_link", "file_download_url",
        "download_uri", "content_link", "storage_url", "resource_url", "material", "file",
        "source", "content", "resource", "original"
    )
    private val attachmentNameKeys = listOf("file_name", "filename", "original_filename", "display_name", "provider_name", "name", "title", "caption")

    data class ImportResult(val grades: List<GradeItem>, val homework: List<HomeworkItem>)

    /** Parses both normal JSON objects and the FGIS datamart's top-level array of typed tables. */
    private fun parseJsonRoot(rawText: String): Any? {
        val source = rawText.removePrefix("\uFEFF").trim()
        return when {
            source.startsWith("{") -> runCatching { JSONObject(source) }.getOrNull()
            source.startsWith("[") -> runCatching { JSONArray(source) }.getOrNull()
            else -> null
        }
    }

    fun looksLikeMarksPayload(body: String): Boolean {
        val root = parseJsonRoot(body) ?: return false
        var found = false
        walk(root, 0) { obj ->
            val map = lowerMap(obj)
            val kind = text(unwrap(map["obj_type"])).lowercase(Locale.ROOT)
            // An empty marks table is authoritative only when the API actually
            // returned its `data` array. An object_type marker without data must
            // not be able to erase the last valid diary snapshot.
            if ((kind == "student_marks" && optArrayIgnoreCase(obj, "data") != null) ||
                (map.containsKey("subject_name") && (map.containsKey("mark_value1") || map.containsKey("mark_value2")))) found = true
        }
        return found
    }

    fun parseImportedText(rawText: String): ImportResult {
        val parsedRoot = parseJsonRoot(rawText)
            ?: throw IllegalArgumentException("Файл не является корректным JSON или HAR")
        val root = parsedRoot as? JSONObject ?: JSONObject().put("data", parsedRoot)
        val gradeMap = LinkedHashMap<String, GradeItem>()
        val homeworkResponses = mutableListOf<Pair<String, String>>()
        val direct = root.toString()
        parseGrades(direct).forEach { gradeMap[it.key] = it }
        homeworkResponses.add("https://www.gosuslugi.ru/school/homework" to direct)

        val logObject = optObjectIgnoreCase(root, "log")
        val entries = logObject?.let { optArrayIgnoreCase(it, "entries") }
        if (entries != null) {
            for (i in 0 until entries.length()) {
                val entry = entries.optJSONObject(i) ?: continue
                val request = optObjectIgnoreCase(entry, "request")
                val response = optObjectIgnoreCase(entry, "response")
                val content = response?.let { optObjectIgnoreCase(it, "content") } ?: continue
                var text = content.optString("text", "")
                if (text.isBlank()) continue
                if (content.optString("encoding").equals("base64", true)) {
                    val decodedText = runCatching {
                        val bytes = android.util.Base64.decode(text, android.util.Base64.DEFAULT)
                        val decoded = if (bytes.size >= 2 && bytes[0] == 0x1f.toByte() && bytes[1] == 0x8b.toByte()) {
                            java.util.zip.GZIPInputStream(ByteArrayInputStream(bytes)).use { it.readBytes() }
                        } else bytes
                        decoded.toString(Charsets.UTF_8)
                    }.getOrNull() ?: continue
                    text = decodedText
                }
                val url = request?.optString("url", "")?.ifBlank { "https://www.gosuslugi.ru/school/homework" } ?: "https://www.gosuslugi.ru/school/homework"
                parseGrades(text).forEach { gradeMap[it.key] = it }
                homeworkResponses.add(url to text)
            }
        }
        val homework = parseHomeworkResponses(homeworkResponses)
        if (gradeMap.isEmpty() && homework.items.isEmpty()) throw IllegalArgumentException("В файле не найдены распознаваемые оценки или домашние задания")
        return ImportResult(gradeMap.values.toList(), homework.items)
    }

    fun parseGrades(body: String): List<GradeItem> {
        val root = parseJsonRoot(body) ?: return emptyList()
        val result = LinkedHashMap<String, GradeItem>()
        val idlessOccurrences = HashMap<String, Int>()
        walk(root, 0) { obj ->
            val map = lowerMap(obj)
            if (!map.containsKey("subject_name") || !map.containsKey("mark_value1")) return@walk
            val value = number(unwrap(map["mark_value1"])) ?: return@walk
            val id = text(unwrap(map["id"] ?: map["marks_id"]))
            val subject = text(unwrap(map["subject_name"])).ifBlank { "Предмет не указан" }
            val dateRaw = text(unwrap(map["mark_date"] ?: map["create_datetime"] ?: map["send_datetime"]))
            val date = normaliseDate(dateRaw)
            val periodRaw = text(unwrap(map["period_name"] ?: map["period_description"] ?: map["period_id"]))
            val weight = number(unwrap(map["weight"]))
            // Keep id-less assessments as distinct rows, but make their keys stable
            // across repeated datamart responses. This prevents duplicate grades
            // when the portal returns the same snapshot more than once during sync.
            val key = if (id.isNotBlank()) sha256("mark:$id") else {
                val fingerprint = listOf(
                    subject, date, value.toString(), number(unwrap(map["mark_value2"]))?.toString().orEmpty(),
                    weight?.toString().orEmpty(), periodRaw,
                    text(unwrap(map["topic"] ?: map["topic_name"] ?: map["theme"] ?: map["theme_name"])),
                    text(unwrap(map["work_type_description"] ?: map["work_type_code"])),
                    text(unwrap(map["work_kind"])),
                    text(unwrap(map["scale_description"] ?: map["scale_code"]))
                ).joinToString("|")
                val occurrence = (idlessOccurrences[fingerprint] ?: 0) + 1
                idlessOccurrences[fingerprint] = occurrence
                val stableId = sha256(fingerprint + "#" + occurrence)
                "idless-$stableId"
            }
            val topic = listOf("topic", "topic_name", "theme", "theme_name", "lesson_topic", "work_topic", "lesson_name", "lesson_title", "topic_description", "work_name").firstNotNullOfOrNull { text(unwrap(map[it])).takeIf(String::isNotBlank) } ?: ""
            result[key] = GradeItem(key, value, number(unwrap(map["mark_value2"])), weight, subject,
                date, normalisePeriod(periodRaw), text(unwrap(map["work_type_description"] ?: map["work_type_code"])),
                text(unwrap(map["work_kind"])), text(unwrap(map["scale_description"] ?: map["scale_code"])), topic)
        }
        return result.values.toList()
    }

    data class HomeworkParseResult(val recognized: Boolean, val items: List<HomeworkItem>)

    fun parseHomework(body: String, url: String): HomeworkParseResult {
        val root = parseJsonRoot(body) ?: return HomeworkParseResult(false, emptyList())
        val lowerUrl = url.lowercase(Locale.ROOT)
        val queryObject = runCatching { URI(url).rawQuery.orEmpty().split('&').firstOrNull { it.substringBefore('=').equals("object", true) }?.substringAfter('=')?.let { java.net.URLDecoder.decode(it, "UTF-8") }?.lowercase(Locale.ROOT).orEmpty() }.getOrDefault("")
        val homeworkEndpoint = lowerUrl.contains("homework") || queryObject.contains("homework")
        var recognized = false
        val endpointObject = root as? JSONObject
        if (homeworkEndpoint && endpointObject != null && (optArrayIgnoreCase(endpointObject, "homeworks") != null || optArrayIgnoreCase(endpointObject, "homework") != null)) {
            // The captured FGIS customservices endpoint can validly return an empty list.
            recognized = true
        }
        val result = LinkedHashMap<String, HomeworkItem>()
        fun visit(
            node: Any?, depth: Int, inheritedHomework: Boolean,
            inheritedSubject: String = "", inheritedLessonDate: String = "",
            allowPlainTaskText: Boolean = false
        ) {
            if (depth > 48 || node == null) return
            when (node) {
                is JSONObject -> {
                    val map = lowerMap(node)
                    val objType = text(map["obj_type"]).lowercase(Locale.ROOT)
                    val context = inheritedHomework || objType.contains("homework") || objType.contains("student_homeworks")
                    val tableData = optArrayIgnoreCase(node, "data")
                    if (objType in setOf("student_homeworks_materials", "student_homeworks", "student_homeworks_students", "student_lessons") && tableData != null) recognized = true
                    val subject = firstText(map, listOf("subject_name", "subject")).ifBlank { inheritedSubject }
                    val lessonDate = firstText(map, listOf("lesson_date", "date", "start_datetime")).ifBlank { inheritedLessonDate }
                    val description = firstText(map, listOf("description", "homework_text", "homework_description", "task_text", "task_description", "assignment_text", "assignment_description", "text", "content"))
                    val hasDate = homeworkDateKeys.any { text(unwrap(map[it])).isNotBlank() }
                    val hasHomeworkId = listOf("homeworks_id", "homework_id", "homework_ids", "student_homeworks_id", "student_homework_ids", "task_id").any { text(unwrap(map[it])).isNotBlank() }
                    val hasSubject = subject.isNotBlank()
                    if (description.isNotBlank() && (hasDate || hasHomeworkId || (context && hasSubject))) {
                        recognized = true
                        val enriched = if (firstText(map, listOf("subject_name", "subject")).isBlank() && subject.isNotBlank()) map + ("subject_name" to subject) else map
                        makeHomework(enriched, description)?.let { result.putIfAbsent(it.key, it) }
                    }
                    // Legacy lesson objects may contain task arrays without an obj_type marker.
                    if (subject.isNotBlank()) {
                        for (taskKey in listOf("homework", "homeworks", "tasks", "assignments", "homework_items")) {
                            val tasks = map[taskKey]
                            if (tasks != null) visit(tasks, depth + 1, true, subject, lessonDate, allowPlainTaskText = true)
                        }
                    }
                    val keys = node.keys()
                    while (keys.hasNext()) {
                        val key = keys.next()
                        visit(node.opt(key), depth + 1, context || key.lowercase(Locale.ROOT).contains("homework"), subject, lessonDate)
                    }
                }
                is JSONArray -> for (i in 0 until node.length()) visit(node.opt(i), depth + 1, inheritedHomework, inheritedSubject, inheritedLessonDate, allowPlainTaskText)
                is String -> if (allowPlainTaskText && inheritedSubject.isNotBlank() && node.isNotBlank()) {
                    val enriched = mapOf("subject_name" to inheritedSubject, "lesson_date" to inheritedLessonDate, "title" to node.trim().take(70))
                    makeHomework(enriched, node)?.let { result.putIfAbsent(it.key, it); recognized = true }
                }
            }
        }
        // The endpoint itself is useful context for legacy payloads which omit obj_type.
        visit(root, 0, homeworkEndpoint)
        return HomeworkParseResult(recognized, result.values.toList())
    }

    private fun makeHomework(map: Map<String, Any?>, description: String): HomeworkItem? {
        @Suppress("DEPRECATION")
        val cleanDescription = Html.fromHtml(description.trim()).toString().trim().take(4000)
        if (cleanDescription.isBlank() || cleanDescription.equals("нет", true) || cleanDescription.equals("без домашнего задания", true)) return null
        val subject = firstText(map, listOf("subject_name", "subject")).ifBlank { "Предмет не указан" }
        val due = normaliseDate(firstText(map, listOf("plan_ready_date", "due_date", "deadline")))
        val issue = normaliseDate(firstText(map, listOf("issue_date", "assigned_date", "created_at")))
        val lesson = normaliseDate(firstText(map, listOf("lesson_date", "date", "start_datetime"))).ifBlank { due.ifBlank { issue } }
        val title = firstText(map, listOf("title", "homework_title", "task_name", "assignment_name", "name", "topic")).ifBlank { cleanDescription.take(70) }.take(180)
        val id = firstText(map, listOf("id", "homeworks_id", "homework_id", "task_id"))
        val key = if (id.isNotBlank()) sha256("homework:$id") else sha256("homework:$subject|$due|$title|$cleanDescription")
        val attachments = extractAttachments(map).toMutableList()
        val materialNames = listOf("materials", "attachments", "files", "documents", "links")
            .flatMap { collectMaterialNames(map[it]) }.distinctBy { normaliseName(it) }
        materialNames.forEach { name ->
            if (attachments.none { normaliseName(it.name) == normaliseName(name) }) attachments += AttachmentItem(name.take(180), "")
        }
        val status = firstText(map, listOf("status")).ifBlank {
            if (listOf("done", "is_completed", "completed").any { text(unwrap(map[it])).equals("true", true) || text(unwrap(map[it])) == "1" }) "Выполнено" else ""
        }
        val sourceIds = (listOf("id", "homeworks_id", "homework_id", "homework_ids", "student_homeworks_id", "student_homework_id", "student_homework_ids")
            .flatMap { collectScalarValues(map[it]) } +
            listOf("issue_lesson_id", "ready_lesson_id", "lesson_id", "lessons_id")
                .flatMap { collectScalarValues(map[it]).map { id -> "lesson:$id" } }).distinct()
        val materialRefs = (listOf("material_id", "materials_id", "material_ids", "materials_ids", "materialid")
            .flatMap { collectScalarValues(map[it]) } +
            listOf("materials", "attachments", "files", "documents")
                .flatMap { collectMaterialRefs(map[it]) }).distinct()
        return HomeworkItem(key, subject, title, cleanDescription, due, lesson, issue, status, attachments, sourceIds, materialRefs)
    }

    fun parseHomeworkResponses(responses: List<Pair<String, String>>): HomeworkParseResult {
        val base = LinkedHashMap<String, HomeworkItem>()
        val catalog = LinkedHashMap<String, MutableList<AttachmentItem>>()
        val relations = LinkedHashMap<String, MutableSet<String>>()
        val directFiles = LinkedHashMap<String, MutableList<AttachmentItem>>()
        var recognized = false

        fun addCatalog(key: String, files: List<AttachmentItem>) {
            if (key.isBlank() || files.isEmpty()) return
            val target = catalog.getOrPut(key) { mutableListOf() }
            files.forEach { file ->
                val identity = if (file.url.isNotBlank()) file.url else "name:${normaliseName(file.name)}"
                if (target.none { (if (it.url.isNotBlank()) it.url else "name:${normaliseName(it.name)}") == identity }) target += file
            }
        }

        for ((url, body) in responses) {
            val parsed = parseHomework(body, url)
            recognized = recognized || parsed.recognized
            parsed.items.forEach { item ->
                val previous = base[item.key]
                base[item.key] = if (previous == null) item else item.copy(
                    attachments = (previous.attachments + item.attachments)
                        .distinctBy { if (it.url.isNotBlank()) it.url else "name:${normaliseName(it.name)}" }.take(24),
                    sourceIds = (previous.sourceIds + item.sourceIds).distinct(),
                    materialRefs = (previous.materialRefs + item.materialRefs).distinct()
                )
            }

            val root = parseJsonRoot(body) ?: continue
            // The FGIS datamart returns separate typed tables. Join them in memory:
            // Materials.id -> Materials.link, Homeworks_Materials -> Homework,
            // Lessons_Materials -> lesson, plus links attached directly to homework.
            fun visitTables(node: Any?, depth: Int) {
                if (depth > 48 || node == null) return
                when (node) {
                    is JSONObject -> {
                        val map = lowerMap(node)
                        val objectType = firstText(map, listOf("obj_type")).lowercase(Locale.ROOT)
                        val data = optArrayIgnoreCase(node, "data")
                        if (objectType.isNotBlank() && data != null) {
                            for (i in 0 until data.length()) {
                                val row = data.optJSONObject(i) ?: continue
                                val rowMap = lowerMap(row)
                                val materialId = firstText(rowMap, listOf("id", "material_id", "materials_id"))
                                val homeworkId = firstText(rowMap, listOf("homework_id", "homeworks_id", "student_homework_id", "student_homeworks_id", "homework_material_id", "homeworks_material_id"))
                                val linkedMaterialId = firstText(rowMap, listOf("material_id", "materials_id", "material_ids", "materials_ids", "materialid"))
                                val lessonId = firstText(rowMap, listOf("lesson_id", "lessons_id", "student_lesson_id", "student_lessons_id"))
                                val files = extractAttachments(rowMap)
                                val isHomeworkRelation = objectType.contains("homework") && homeworkId.isNotBlank() && linkedMaterialId.isNotBlank()
                                if (objectType.contains("material") && !isHomeworkRelation && files.isNotEmpty()) {
                                    addCatalog(materialId, files)
                                    listOf("file_name", "filename", "original_filename", "display_name", "name", "title", "caption").forEach { labelKey ->
                                        val label = firstText(rowMap, listOf(labelKey))
                                        if (label.isNotBlank()) addCatalog("name:${normaliseName(label)}", files)
                                    }
                                }
                                if (homeworkId.isNotBlank() && linkedMaterialId.isNotBlank()) {
                                    relations.getOrPut(homeworkId) { linkedSetOf() }.add(linkedMaterialId)
                                }
                                if (objectType.contains("lesson") && objectType.contains("material") && lessonId.isNotBlank() && linkedMaterialId.isNotBlank()) {
                                    relations.getOrPut("lesson:$lessonId") { linkedSetOf() }.add(linkedMaterialId)
                                }
                                if (homeworkId.isNotBlank() && files.isNotEmpty()) {
                                    val target = directFiles.getOrPut(homeworkId) { mutableListOf() }
                                    files.forEach { file ->
                                        if (target.none { it.url == file.url && it.name == file.name }) target += file
                                    }
                                }
                            }
                        }
                        val keys = node.keys()
                        while (keys.hasNext()) visitTables(node.opt(keys.next()), depth + 1)
                    }
                    is JSONArray -> for (i in 0 until node.length()) visitTables(node.opt(i), depth + 1)
                }
            }
            visitTables(root, 0)
        }

        val joined = base.values.map { item ->
            val refs = (item.materialRefs + item.sourceIds.flatMap { relations[it].orEmpty() }).distinct()
            val linkedFiles = refs.flatMap { ref ->
                catalog[ref].orEmpty() + catalog["name:${normaliseName(ref)}"].orEmpty()
            }
            val direct = item.sourceIds.flatMap { id -> directFiles[id].orEmpty() }
            item.copy(attachments = (item.attachments + linkedFiles + direct)
                .distinctBy { if (it.url.isNotBlank()) it.url else "name:${normaliseName(it.name)}" }.take(24))
        }
        return HomeworkParseResult(recognized, joined)
    }

    private fun optObjectIgnoreCase(obj: JSONObject, wanted: String): JSONObject? {
        val keys = obj.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            if (key.equals(wanted, true)) return obj.optJSONObject(key)
        }
        return null
    }

    private fun optArrayIgnoreCase(obj: JSONObject, wanted: String): JSONArray? {
        val keys = obj.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            if (key.equals(wanted, true)) return obj.optJSONArray(key)
        }
        return null
    }

    private fun normaliseName(value: String): String = java.text.Normalizer.normalize(value.substringAfterLast('/'), java.text.Normalizer.Form.NFKC)
        .lowercase(Locale.ROOT).replace('ё', 'е').replace(Regex("\\s+"), " ").trim()

    private fun collectMaterialNames(value: Any?, depth: Int = 0): List<String> {
        if (depth > 8 || value == null || value == JSONObject.NULL) return emptyList()
        return when (value) {
            is JSONArray -> (0 until value.length()).flatMap { collectMaterialNames(value.opt(it), depth + 1) }
            is JSONObject -> {
                val map = lowerMap(value)
                val direct = attachmentNameKeys.firstNotNullOfOrNull { key ->
                    firstText(map, listOf(key)).takeIf(String::isNotBlank)
                }
                val nested = listOf("items", "files", "materials", "attachments", "documents", "links", "resources", "file", "download", "additional_content", "content", "metadata", "meta")
                    .flatMap { key -> collectMaterialNames(map[key], depth + 1) }
                (listOfNotNull(direct) + nested).distinctBy { normaliseName(it) }
            }
            is String -> {
                val raw = value.trim()
                if (raw.isBlank() || raw.startsWith("https://", true) || raw.startsWith("http://", true)) emptyList()
                else listOf(raw.substringAfterLast('/').take(180))
            }
            else -> emptyList()
        }
    }

    private fun collectMaterialRefs(value: Any?, depth: Int = 0): List<String> {
        if (depth > 6 || value == null || value == JSONObject.NULL) return emptyList()
        return when (value) {
            is JSONArray -> (0 until value.length()).flatMap { collectMaterialRefs(value.opt(it), depth + 1) }
            is JSONObject -> {
                val map = lowerMap(value)
                val refs = mutableListOf<String>()
                listOf("material_id", "materials_id", "material_ids", "materials_ids", "materialid", "id").forEach { key ->
                    refs += collectScalarValues(map[key])
                }
                listOf("file_name", "filename", "original_filename", "display_name", "name", "title", "caption").forEach { key ->
                    val name = firstText(map, listOf(key))
                    if (name.isNotBlank()) refs += "name:${normaliseName(name)}"
                }
                listOf("items", "files", "materials", "attachments", "documents", "links", "resources", "file", "download", "additional_content", "content", "metadata", "meta").forEach { key ->
                    refs += collectMaterialRefs(map[key], depth + 1)
                }
                refs.distinct()
            }
            is String -> {
                val raw = value.trim()
                if (raw.isBlank() || raw.startsWith("https://", true) || raw.startsWith("http://", true)) emptyList()
                else listOf("name:${normaliseName(raw)}")
            }
            else -> emptyList()
        }
    }

    private fun collectScalarValues(value: Any?): List<String> = when (value) {
        null, JSONObject.NULL -> emptyList()
        is JSONArray -> (0 until value.length()).flatMap { collectScalarValues(value.opt(it)) }
        is JSONObject -> {
            val map = lowerMap(value)
            val scalar = listOf("value", "id", "text", "name").firstNotNullOfOrNull { key -> map[key]?.takeIf { it !is JSONObject && it !is JSONArray && it != JSONObject.NULL } }
            if (scalar == null) emptyList() else listOf(text(scalar)).filter(String::isNotBlank)
        }
        else -> listOf(text(unwrap(value))).filter(String::isNotBlank)
    }

    private fun extractAttachments(map: Map<String, Any?>): List<AttachmentItem> {
        val out = LinkedHashMap<String, AttachmentItem>()
        fun isUrlField(key: String): Boolean {
            val normalized = key.lowercase(Locale.ROOT).replace('-', '_')
            return normalized in attachmentUrlKeys || normalized in setOf("attachments", "materials", "files", "documents", "links") || normalized.endsWith("_url") ||
                normalized.endsWith("_uri") || normalized.endsWith("_link") ||
                normalized.endsWith("_href") || normalized.endsWith("_download")
        }
        fun walk(node: Any?, depth: Int, inheritedName: String = "", parentKey: String = "") {
            if (depth > 12 || node == null) return
            when (node) {
                is JSONObject -> {
                    val obj = lowerMap(node)
                    val name = attachmentNameKeys.firstNotNullOfOrNull { key ->
                        text(unwrap(obj[key])).takeIf(String::isNotBlank)
                    } ?: inheritedName.ifBlank { "Файл" }
                    val mime = firstText(obj, listOf("mime_type", "content_type", "extension", "type"))
                    // URL properties differ by portal version; inspect every URL-like field,
                    // including nested value/href DTO wrappers.
                    obj.forEach { (key, value) ->
                        if (isUrlField(key)) {
                            val url = normalizeAttachmentUrl(text(unwrap(value)))
                            if (url != null) out.putIfAbsent(url, AttachmentItem(name.take(180), url, mime))
                        }
                    }
                    if (isUrlField(parentKey)) {
                        val wrapped = listOf("value", "url", "href", "uri", "link", "download").firstNotNullOfOrNull { key ->
                            normalizeAttachmentUrl(text(unwrap(obj[key])))
                        }
                        if (wrapped != null) out.putIfAbsent(wrapped, AttachmentItem(name.take(180), wrapped, mime))
                    }
                    if (out.size < 24) {
                        val explicitName = firstText(obj, listOf("file_name", "filename", "original_filename", "display_name", "provider_name"))
                        if (explicitName.isNotBlank() && obj.keys.none(::isUrlField)) {
                            val label = name.takeIf { it != "Файл" } ?: explicitName
                            val extension = firstText(obj, listOf("extension")).trim().removePrefix(".")
                            val finalName = if (extension.isNotBlank() && !label.contains('.')) "$label.$extension" else label
                            out.putIfAbsent("name:${normaliseName(finalName)}", AttachmentItem(finalName.take(180), "", mime))
                        }
                        val keys = node.keys()
                        while (keys.hasNext() && out.size < 24) {
                            val key = keys.next()
                            val value = node.opt(key)
                            val inherited = if (attachmentNameKeys.contains(key.lowercase(Locale.ROOT))) text(unwrap(value)).ifBlank { inheritedName } else name
                            walk(value, depth + 1, inherited, key)
                        }
                    }
                }
                is JSONArray -> for (i in 0 until node.length()) walk(node.opt(i), depth + 1, inheritedName, parentKey)
                is String -> if (isUrlField(parentKey)) {
                    val url = normalizeAttachmentUrl(node)
                    if (url != null) out.putIfAbsent(url, AttachmentItem(inheritedName.ifBlank { "Файл" }, url))
                }
            }
        }
        walk(JSONObject(map), 0)
        return out.values.take(24).toList()
    }

    private fun normalizeAttachmentUrl(value: String): String? {
        @Suppress("DEPRECATION")
        var raw = Html.fromHtml(value.trim()).toString()
            .replace("\\:", ":").replace("\\/", "/")
            .removePrefix("<").removeSuffix(">")
        if (raw.isBlank() || raw.length > 4096) return null
        if (raw.startsWith("//")) raw = "https:$raw"
        else if (raw.startsWith("/")) raw = "https://www.gosuslugi.ru$raw"
        else if (raw.startsWith("www.", true)) raw = "https://$raw"
        return runCatching {
            val uri = URI(raw)
            val host = uri.host?.lowercase(Locale.ROOT)?.trimEnd('.') ?: return null
            if (!uri.scheme.equals("https", true) || uri.userInfo != null || host.isBlank()) return null
            if (host == "localhost" || host == "localhost.localdomain" || host.endsWith(".local")) return null
            if (host.matches(Regex("\\d{1,3}(?:\\.\\d{1,3}){3}"))) {
                val octets = host.split('.').map { it.toIntOrNull() ?: return null }
                if (octets.any { it !in 0..255 } || octets[0] == 10 || octets[0] == 127 || octets[0] == 0 ||
                    (octets[0] == 169 && octets[1] == 254) || (octets[0] == 172 && octets[1] in 16..31) ||
                    (octets[0] == 192 && octets[1] == 168)) return null
            }
            uri.toASCIIString()
        }.getOrNull()
    }

    private fun walk(node: Any?, depth: Int, block: (JSONObject) -> Unit) {
        if (depth > 48 || node == null) return
        when (node) {
            is JSONObject -> {
                block(node)
                val keys = node.keys(); while (keys.hasNext()) walk(node.opt(keys.next()), depth + 1, block)
            }
            is JSONArray -> for (i in 0 until node.length()) walk(node.opt(i), depth + 1, block)
        }
    }

    private fun lowerMap(obj: JSONObject): Map<String, Any?> {
        val out = HashMap<String, Any?>(); val keys = obj.keys()
        while (keys.hasNext()) { val key = keys.next(); out[key.lowercase(Locale.ROOT)] = obj.opt(key) }
        return out
    }

    private fun unwrap(value: Any?): Any? {
        var current = value
        repeat(4) {
            val obj = current as? JSONObject ?: return current
            val map = lowerMap(obj)
            val next = listOf("value", "text", "label", "name", "description").firstNotNullOfOrNull { map[it]?.takeUnless { it == JSONObject.NULL || it == "" } }
            if (next == null) return current
            current = next
        }
        return current
    }

    private fun number(value: Any?): Double? {
        val raw = text(value).replace(',', '.').trim()
        val n = raw.toDoubleOrNull() ?: return null
        return n.takeIf { it.isFinite() && abs(it) < 100000.0 }
    }

    private fun text(value: Any?): String = when (value) {
        null, JSONObject.NULL -> ""
        is String -> value.trim()
        is Number, is Boolean -> value.toString()
        else -> ""
    }

    private fun firstText(map: Map<String, Any?>, keys: List<String>): String = keys.firstNotNullOfOrNull { k -> text(unwrap(map[k])).takeIf(String::isNotBlank) } ?: ""

    private fun normaliseDate(raw: String): String {
        if (raw.isBlank()) return ""
        val value = raw.trim()
        val candidate = Regex("^(\\d{4}-\\d{2}-\\d{2})").find(value)?.groupValues?.get(1)
        val formats = listOf("yyyy-MM-dd", "dd.MM.yyyy", "d.M.yyyy", "dd/MM/yyyy", "d/M/yyyy", "yyyy/MM/dd", "dd-MM-yyyy")
        val candidates = buildList {
            if (candidate != null) add(candidate)
            add(value.take(10))
        }.distinct()
        for (dateValue in candidates) {
            for (pattern in formats) {
                val parsed = runCatching {
                    val parser = SimpleDateFormat(pattern, Locale.ROOT).apply {
                        isLenient = false
                        timeZone = TimeZone.getTimeZone("UTC")
                    }
                    parser.parse(dateValue)
                }.getOrNull() ?: continue
                return SimpleDateFormat("yyyy-MM-dd", Locale.ROOT).apply {
                    timeZone = TimeZone.getTimeZone("UTC")
                }.format(parsed)
            }
        }
        return ""
    }

    private fun normalisePeriod(raw: String): String {
        if (raw.isBlank()) return "Не указан"
        val m = Regex("(?i)(IV|III|II|I|[1-4])\\s*(четверт\\w*|полугоди\\w*|триместр\\w*)").find(raw)
        return m?.value?.replace(Regex("\\s+"), " ") ?: raw.takeLast(64)
    }

    private fun sha256(value: String): String = MessageDigest.getInstance("SHA-256").digest(value.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
}

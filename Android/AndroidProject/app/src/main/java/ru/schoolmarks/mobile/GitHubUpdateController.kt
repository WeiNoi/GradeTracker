package ru.schoolmarks.mobile

import android.app.Activity
import android.app.AlertDialog
import android.app.ProgressDialog
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.widget.Toast
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.Future
import java.util.concurrent.atomic.AtomicBoolean

/** Checks GitHub Releases and installs verified APK updates through Android's package installer. */
internal object GitHubUpdateController {
    private const val RELEASES_API = "https://api.github.com/repos/WeiNoi/GradeTracker/releases?per_page=50"
    private const val APK_ASSET_NAME = "MoiZnaniya-debug.apk"
    private const val PREF_LAST_CHECK = "update_last_check_at"
    private const val PREF_DISMISSED_TAG = "update_dismissed_tag"
    private const val CHECK_INTERVAL_MS = 5 * 60 * 1000L
    private const val MAX_APK_BYTES = 150L * 1024L * 1024L
    private const val APK_MIME = "application/vnd.android.package-archive"

    private val worker = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())

    @Volatile private var checking = false
    @Volatile private var mainActivityResumed = false
    @Volatile private var waitingForInstallPermission = false
    @Volatile private var pendingInstallFile: File? = null
    @Volatile private var downloadFuture: Future<*>? = null
    @Volatile private var currentProgressDialog: ProgressDialog? = null

    data class ReleaseInfo(
        val tag: String,
        val version: String,
        val title: String,
        val notes: String,
        val downloadUrl: String,
        val assetSize: Long,
        val sha256: String?
    )

    fun onMainActivityPaused() {
        mainActivityResumed = false
    }

    fun onMainActivityResumed(activity: Activity) {
        mainActivityResumed = true

        if (waitingForInstallPermission) {
            waitingForInstallPermission = false
            val apk = pendingInstallFile
            if (apk != null && apk.isFile && canInstallPackages(activity)) {
                pendingInstallFile = null
                launchPackageInstaller(activity, apk)
            } else {
                pendingInstallFile = null
                Toast.makeText(activity, "Разрешение на установку не предоставлено. Обновление не установлено.", Toast.LENGTH_LONG).show()
            }
            return
        }

        if (checking || activity.isFinishing || activity.isDestroyed) return
        val prefs = activity.getSharedPreferences("grade_tracker_settings", Activity.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        val lastCheck = prefs.getLong(PREF_LAST_CHECK, 0L)
        if (now - lastCheck < CHECK_INTERVAL_MS) return

        // Persist before the request so rapid resume callbacks cannot start parallel checks.
        prefs.edit().putLong(PREF_LAST_CHECK, now).apply()
        checking = true
        worker.execute {
            val latest = runCatching { fetchLatestRelease() }.getOrNull()
            mainHandler.post {
                checking = false
                if (!mainActivityResumed || activity.isFinishing || activity.isDestroyed) return@post
                if (latest == null || !isNewerVersion(latest.version, BuildConfig.VERSION_NAME)) return@post
                val dismissed = prefs.getString(PREF_DISMISSED_TAG, null)
                if (dismissed == latest.tag) return@post
                showUpdatePrompt(activity, latest)
            }
        }
    }

    fun checkForUpdatesManually(activity: Activity, onResult: (String) -> Unit) {
        if (activity.isFinishing || activity.isDestroyed) return
        if (checking) {
            onResult("Проверка обновлений уже выполняется. Дождитесь её завершения.")
            return
        }

        checking = true
        activity.getSharedPreferences("grade_tracker_settings", Activity.MODE_PRIVATE)
            .edit()
            .putLong(PREF_LAST_CHECK, System.currentTimeMillis())
            .apply()
        onResult("Проверяем наличие обновлений на GitHub…")

        worker.execute {
            val result = runCatching { fetchLatestRelease() }
            mainHandler.post {
                checking = false
                if (activity.isFinishing || activity.isDestroyed) return@post

                result.onSuccess { latest ->
                    if (isNewerVersion(latest.version, BuildConfig.VERSION_NAME)) {
                        onResult("Доступно обновление до версии ${latest.version}.")
                        showUpdatePrompt(activity, latest)
                    } else {
                        onResult("Обновлений нет. Установлена последняя версия ${BuildConfig.VERSION_NAME}.")
                    }
                }.onFailure { error ->
                    onResult("Не удалось проверить обновления: ${error.message ?: "ошибка сети"}.")
                }
            }
        }
    }

    private fun fetchLatestRelease(): ReleaseInfo {
        val connection = (URL(RELEASES_API).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 12_000
            readTimeout = 20_000
            instanceFollowRedirects = true
            setRequestProperty("Accept", "application/vnd.github+json")
            setRequestProperty("X-GitHub-Api-Version", "2022-11-28")
            setRequestProperty("User-Agent", "MoiZnaniya-Android-Updater/0.9.4")
        }

        try {
            val status = connection.responseCode
            if (status !in 200..299) error("GitHub вернул HTTP $status")
            val releases = connection.inputStream.bufferedReader(Charsets.UTF_8).use {
                org.json.JSONArray(it.readText())
            }

            var bestInfo: ReleaseInfo? = null
            var bestVersion: List<Int>? = null

            for (index in 0 until releases.length()) {
                val json = releases.optJSONObject(index) ?: continue
                if (json.optBoolean("draft", true) || json.optBoolean("prerelease", true)) continue

                // Release tracks are repository-wide, so Android only accepts android-X.Y.Z tags.
                val tag = json.optString("tag_name").trim()
                val taggedVersion = parseAndroidReleaseVersion(tag) ?: continue

                val assets = json.optJSONArray("assets") ?: continue
                var apkAsset: JSONObject? = null
                for (assetIndex in 0 until assets.length()) {
                    val asset = assets.optJSONObject(assetIndex) ?: continue
                    if (asset.optString("name") == APK_ASSET_NAME) {
                        apkAsset = asset
                        break
                    }
                }
                val asset = apkAsset ?: continue
                val downloadUrl = asset.optString("browser_download_url")
                val parsedUrl = Uri.parse(downloadUrl)
                if (!parsedUrl.scheme.equals("https", true) || !parsedUrl.host.equals("github.com", true)) continue

                val size = asset.optLong("size", 0L)
                if (size <= 0L || size > MAX_APK_BYTES) continue
                val digestField = asset.optString("digest").trim()
                val sha256 = digestField.takeIf { it.startsWith("sha256:", true) }
                    ?.substringAfter(':')
                    ?.lowercase(Locale.ROOT)
                    ?.takeIf { it.matches(Regex("[0-9a-f]{64}")) }
                    ?: continue

                val info = ReleaseInfo(
                    tag = tag,
                    version = taggedVersion.first,
                    title = json.optString("name").ifBlank { "Мои знания ${taggedVersion.first}" },
                    notes = json.optString("body").trim().take(5000),
                    downloadUrl = downloadUrl,
                    assetSize = size,
                    sha256 = sha256
                )

                if (bestVersion == null || compareVersions(taggedVersion.second, bestVersion!!) > 0) {
                    bestVersion = taggedVersion.second
                    bestInfo = info
                }
            }

            return bestInfo ?: error("Стабильный Android-релиз с APK не найден")
        } finally {
            connection.disconnect()
        }
    }

    private fun parseAndroidReleaseVersion(tag: String): Pair<String, List<Int>>? {
        val match = Regex("^android-v?(\\d+\\.\\d+\\.\\d+)$", RegexOption.IGNORE_CASE).matchEntire(tag)
            ?: return null
        val version = match.groupValues[1]
        val parsed = parseVersion(version) ?: return null
        return version to parsed
    }

    private fun compareVersions(left: List<Int>, right: List<Int>): Int {
        for (index in 0..2) {
            val comparison = left[index].compareTo(right[index])
            if (comparison != 0) return comparison
        }
        return 0
    }

    private fun parseVersion(raw: String): List<Int>? {
        val match = Regex("^v?(\\d+)\\.(\\d+)\\.(\\d+)(?:[-+].*)?$", RegexOption.IGNORE_CASE).matchEntire(raw.trim()) ?: return null
        return match.groupValues.drop(1).take(3).mapNotNull { it.toIntOrNull() }.takeIf { it.size == 3 }
    }

    private fun isNewerVersion(candidate: String, installed: String): Boolean {
        val remote = parseVersion(candidate) ?: return false
        val local = parseVersion(installed) ?: return false
        for (index in 0..2) {
            if (remote[index] != local[index]) return remote[index] > local[index]
        }
        return false
    }

    private fun showUpdatePrompt(activity: Activity, release: ReleaseInfo) {
        if (activity.isFinishing || activity.isDestroyed) return
        val details = buildString {
            append(release.title)
            append("\nУстановлена версия: ").append(BuildConfig.VERSION_NAME)
            append("\nДоступна версия: ").append(release.version)
            if (release.notes.isNotBlank()) append("\n\nЧто нового:\n").append(release.notes)
            append("\n\nРазмер APK: ").append(formatBytes(release.assetSize))
        }

        AlertDialog.Builder(activity)
            .setTitle("Доступно обновление")
            .setMessage(details)
            .setPositiveButton("Скачать и установить") { _, _ -> downloadAndInstall(activity, release) }
            .setNegativeButton("Позже") { _, _ ->
                activity.getSharedPreferences("grade_tracker_settings", Activity.MODE_PRIVATE)
                    .edit().putString(PREF_DISMISSED_TAG, release.tag).apply()
            }
            .setOnCancelListener {
                activity.getSharedPreferences("grade_tracker_settings", Activity.MODE_PRIVATE)
                    .edit().putString(PREF_DISMISSED_TAG, release.tag).apply()
            }
            .show()
    }

    private fun downloadAndInstall(activity: Activity, release: ReleaseInfo) {
        if (activity.isFinishing || activity.isDestroyed) return
        val cancelled = AtomicBoolean(false)
        val progress = ProgressDialog(activity).apply {
            setTitle("Обновление «Мои знания»")
            setMessage("Скачивание версии ${release.version} из GitHub…")
            setProgressStyle(ProgressDialog.STYLE_HORIZONTAL)
            max = 100
            progress = 0
            setCancelable(true)
            setCanceledOnTouchOutside(false)
            setOnCancelListener {
                cancelled.set(true)
                downloadFuture?.cancel(true)
                currentProgressDialog = null
            }
            show()
        }
        currentProgressDialog = progress

        downloadFuture = worker.submit {
            val result = runCatching { downloadVerifiedApk(activity, release, cancelled) }
            mainHandler.post {
                if (progress.isShowing) progress.dismiss()
                if (currentProgressDialog === progress) currentProgressDialog = null
                if (cancelled.get()) return@post
                result.onSuccess { apk ->
                    if (activity.isFinishing || activity.isDestroyed) return@onSuccess
                    installOrRequestPermission(activity, apk)
                }.onFailure { error ->
                    if (!activity.isFinishing && !activity.isDestroyed) {
                        Toast.makeText(activity, "Не удалось скачать обновление: ${error.message ?: "ошибка сети"}", Toast.LENGTH_LONG).show()
                    }
                }
            }
        }
    }

    private fun downloadVerifiedApk(activity: Activity, release: ReleaseInfo, cancelled: AtomicBoolean): File {
        val updateDir = File(activity.cacheDir, "updates").apply { mkdirs() }
        val temporary = File(updateDir, "MoiZnaniya-${release.version}.apk.part")
        val destination = File(updateDir, "MoiZnaniya-${release.version}.apk")
        temporary.delete()

        val connection = (URL(release.downloadUrl).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 20_000
            readTimeout = 30_000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "MoiZnaniya-Android-Updater/0.9.4")
            setRequestProperty("Accept", "application/vnd.android.package-archive")
        }

        return try {
            val status = connection.responseCode
            if (status !in 200..299) error("GitHub вернул HTTP $status")
            if (!connection.url.protocol.equals("https", true)) error("Загрузка по незащищённому соединению запрещена")

            val expectedSize = release.assetSize
            val digest = MessageDigest.getInstance("SHA-256")
            var downloaded = 0L
            connection.inputStream.use { input ->
                FileOutputStream(temporary).use { output ->
                    val buffer = ByteArray(64 * 1024)
                    while (true) {
                        if (cancelled.get() || Thread.currentThread().isInterrupted) throw InterruptedException("Загрузка отменена")
                        val count = input.read(buffer)
                        if (count < 0) break
                        downloaded += count
                        if (downloaded > MAX_APK_BYTES || downloaded > expectedSize) error("Размер APK превышает ожидаемый")
                        digest.update(buffer, 0, count)
                        output.write(buffer, 0, count)
                        val percent = ((downloaded * 100L) / expectedSize).toInt().coerceIn(0, 100)
                        mainHandler.post {
                            currentProgressDialog?.takeIf { it.isShowing }?.progress = percent
                        }
                    }
                    output.fd.sync()
                }
            }

            if (downloaded != expectedSize) error("Размер загруженного APK не совпадает с релизом")
            val actualHash = digest.digest().joinToString("") { "%02x".format(Locale.ROOT, it.toInt() and 0xff) }
            if (release.sha256 != null && !actualHash.equals(release.sha256, true)) {
                error("Контрольная сумма APK не совпадает. Установка отменена")
            }
            if (release.sha256 == null) error("GitHub не предоставил SHA-256 APK. Установка отменена")
            if (!temporary.renameTo(destination)) error("Не удалось подготовить APK к установке")
            destination
        } catch (error: Throwable) {
            temporary.delete()
            throw error
        } finally {
            connection.disconnect()
        }
    }

    private fun installOrRequestPermission(activity: Activity, apk: File) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !canInstallPackages(activity)) {
            pendingInstallFile = apk
            waitingForInstallPermission = true
            AlertDialog.Builder(activity)
                .setTitle("Разрешите установку обновлений")
                .setMessage("Android требует разрешить установку приложений из источника «Мои знания». После возврата приложение продолжит установку.")
                .setPositiveButton("Открыть настройки") { _, _ ->
                    runCatching {
                        activity.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${activity.packageName}")))
                    }.onFailure {
                        waitingForInstallPermission = false
                        pendingInstallFile = null
                        Toast.makeText(activity, "Не удалось открыть настройки установки APK.", Toast.LENGTH_LONG).show()
                    }
                }
                .setNegativeButton("Отмена") { _, _ ->
                    waitingForInstallPermission = false
                    pendingInstallFile = null
                }
                .setOnCancelListener {
                    waitingForInstallPermission = false
                    pendingInstallFile = null
                }
                .show()
        } else {
            launchPackageInstaller(activity, apk)
        }
    }

    private fun canInstallPackages(activity: Activity): Boolean =
        Build.VERSION.SDK_INT < Build.VERSION_CODES.O || activity.packageManager.canRequestPackageInstalls()

    private fun launchPackageInstaller(activity: Activity, apk: File) {
        runCatching {
            val authority = "${BuildConfig.APPLICATION_ID}.updates"
            val contentUri = FileProvider.getUriForFile(activity, authority, apk)
            val installIntent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(contentUri, APK_MIME)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            activity.startActivity(installIntent)
        }.onFailure {
            Toast.makeText(activity, "Android не смог открыть установщик: ${it.message ?: "ошибка"}", Toast.LENGTH_LONG).show()
        }
    }

    private fun formatBytes(bytes: Long): String = when {
        bytes >= 1024L * 1024L -> String.format(Locale.getDefault(), "%.1f МБ", bytes / (1024.0 * 1024.0))
        bytes >= 1024L -> String.format(Locale.getDefault(), "%.0f КБ", bytes / 1024.0)
        else -> "$bytes Б"
    }
}
package ru.schoolmarks.mobile

import android.Manifest
import android.app.Activity
import android.app.DownloadManager
import android.app.Dialog
import android.content.BroadcastReceiver
import android.content.ClipboardManager
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.os.Message
import android.view.Gravity
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.ColorDrawable
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.webkit.CookieManager
import android.webkit.JsResult
import android.webkit.JsPromptResult
import android.webkit.WebResourceError
import android.webkit.JavascriptInterface
import android.webkit.MimeTypeMap
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.webkit.WebStorage
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.ScrollView
import android.widget.Toast
import android.text.InputType
import android.text.method.PasswordTransformationMethod
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.net.URI
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.security.SecureRandom
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.PBEKeySpec

class MainActivity : Activity() {
    private lateinit var dashboard: WebView
    private lateinit var portal: WebView
    private lateinit var root: FrameLayout
    private lateinit var portalLayer: LinearLayout
    private lateinit var portalCaption: TextView
    private lateinit var portalBar: LinearLayout
    private lateinit var portalBackButton: Button
    private lateinit var portalChromeClient: WebChromeClient
    private val authPopups = mutableListOf<WebView>()
    private lateinit var store: TrackerStore

    private val handler = Handler(Looper.getMainLooper())
    private val captureExecutor = Executors.newSingleThreadExecutor()
    private val prefs by lazy { getSharedPreferences("grade_tracker_settings", MODE_PRIVATE) }
    private var autoRefreshRunnable: Runnable? = null
    private var autoRefreshEnabled = false
    private var refreshValue = 5
    private var refreshUnit = "мин"
    private var persistSession = true
    private var lastUpdated = "—"
    private var snapshotRevision = 0L
    private var downloadReceiverRegistered = false
    private var pendingDownload: Triple<String, String, String>? = null
    private var pendingMaterialName: String? = null
    private var materialSearchRunnable: Runnable? = null
    private val downloadSources = java.util.concurrent.ConcurrentHashMap<Long, Pair<String, String>>()
    private val downloadReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action != DownloadManager.ACTION_DOWNLOAD_COMPLETE) return
            val id = intent.getLongExtra(DownloadManager.EXTRA_DOWNLOAD_ID, -1L)
            if (id < 0) return
            val manager = getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager
            val query = DownloadManager.Query().setFilterById(id)
            manager.query(query).use { cursor ->
                if (!cursor.moveToFirst()) return
                val statusIndex = cursor.getColumnIndex(DownloadManager.COLUMN_STATUS)
                val source = downloadSources.remove(id)
                if (statusIndex < 0 || cursor.getInt(statusIndex) != DownloadManager.STATUS_SUCCESSFUL) {
                    runOnUiThread {
                        Toast.makeText(this@MainActivity, "Не удалось получить файл напрямую. Открываю материал в авторизованном дневнике.", Toast.LENGTH_LONG).show()
                        openAttachmentInPortal(source)
                    }
                    return
                }
                val mimeIndex = cursor.getColumnIndex(DownloadManager.COLUMN_MEDIA_TYPE)
                val mime = if (mimeIndex >= 0) cursor.getString(mimeIndex)?.lowercase(Locale.ROOT) else null
                val uri = manager.getUriForDownloadedFile(id) ?: return
                val htmlResponse = runCatching {
                    contentResolver.openInputStream(uri)?.use { stream ->
                        val head = ByteArray(768)
                        val count = stream.read(head).coerceAtLeast(0)
                        val prefix = String(head, 0, count, Charsets.UTF_8).trimStart('\uFEFF', ' ', '\n', '\r', '\t').lowercase(Locale.ROOT)
                        prefix.startsWith("<!doctype html") || prefix.startsWith("<html") || prefix.startsWith("<head")
                    } ?: false
                }.getOrDefault(false)
                if (mime?.contains("text/html") == true || mime?.contains("application/xhtml") == true || htmlResponse) {
                    manager.remove(id)
                    runOnUiThread {
                        Toast.makeText(this@MainActivity, "Портал вернул страницу доступа вместо файла. Открываю её в авторизованном дневнике.", Toast.LENGTH_LONG).show()
                        openAttachmentInPortal(source)
                    }
                    return
                }
                val open = Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime ?: "*/*")
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                runCatching { startActivity(open) }.onFailure {
                    Toast.makeText(this@MainActivity, "Файл скачан. Не найдено приложение для его открытия.", Toast.LENGTH_LONG).show()
                }
            }
        }
    }
    private var portalVisible = false
    @Volatile private var syncInProgress = false
    @Volatile private var syncStage = SyncStage.IDLE
    private var gradeSnapshot = LinkedHashMap<String, GradeItem>()
    private var homeworkSnapshot = LinkedHashMap<String, HomeworkItem>()
    private var homeworkSnapshotSeen = false
    private var markSnapshotSeen = false
    private val homeworkPayloads = mutableListOf<Pair<String, String>>()
    private var lastStatus = "Готово"
    private var darkTheme = true
    private var syncTimeout: Runnable? = null
    private var transitionToHomework: Runnable? = null
    private var finishHomework: Runnable? = null
    private var lastBackPressed = 0L
    private var documentStartScriptAvailable = false
    private var startupFailureShown = false

    private enum class SyncStage { IDLE, MARKS, HOMEWORK }

    companion object {
        private const val MARKS_URL = "https://www.gosuslugi.ru/school/marks"
        private const val HOMEWORK_URL = "https://www.gosuslugi.ru/school/homework"
        private const val MAX_CAPTURE_BYTES = 8 * 1024 * 1024
        private const val REQUEST_IMPORT = 4101
        private const val REQUEST_EXPORT = 4102

        private val PORTAL_HOOK = """
            (function () {
              if (window.__gradeTrackerHookInstalled) return;
              window.__gradeTrackerHookInstalled = true;
              function absoluteUrl(value) {
                try { return new URL(String(value || ''), location.href).href; }
                catch (_) { return ''; }
              }
              function send(url, method, status, body) {
                try {
                  var u = absoluteUrl(url);
                  var parsed = new URL(u);
                  var host = (parsed.hostname || '').toLowerCase();
                  if (parsed.protocol !== 'https:' || !(host === 'gosuslugi.ru' || host.endsWith('.gosuslugi.ru'))) return;
                  var path = (parsed.pathname || '').toLowerCase();
                  if (!(path.indexOf('/api/') === 0 || path.indexOf('/school/') >= 0 || path.indexOf('/myschool/') >= 0 || path.indexOf('homework') >= 0 || path.indexOf('materials') >= 0 || path.indexOf('datamart') >= 0)) return;
                  if (typeof body !== 'string' || body.length === 0 || body.length > 8388608) return;
                  var payload = JSON.stringify({
                    url: u,
                    method: String(method || 'GET').toUpperCase(),
                    status: Number(status || 0),
                    body: body
                  });
                  // WebMessageListener only accepts messages from the main frame.
                  // Calls made by an allowed same-origin iframe use the guarded fallback.
                  var secureBridge = (window === window.top) ? window.GradeTrackerPortalSecure : null;
                  if (secureBridge && typeof secureBridge.postMessage === 'function') {
                    secureBridge.postMessage(payload);
                  } else {
                    var bridge = window.GradeTrackerPortal;
                    if (bridge && typeof bridge.onResponse === 'function') {
                      bridge.onResponse(u, String(method || 'GET').toUpperCase(), Number(status || 0), body);
                    }
                  }
                } catch (_) {}
              }
              var nativeFetch = window.fetch;
              if (nativeFetch) {
                window.fetch = function(input, init) {
                  var url = (typeof input === 'string' || input instanceof URL) ? String(input) : (input && input.url) || '';
                  var method = (init && init.method) || (input && input.method) || 'GET';
                  return nativeFetch.apply(this, arguments).then(function(response) {
                    try {
                      var clone = response.clone();
                      var type = (clone.headers && clone.headers.get('content-type')) || '';
                      var route = absoluteUrl(url || response.url);
                      var pathname = new URL(route).pathname.toLowerCase();
                      var apiRoute = pathname.indexOf('/api/') === 0 || pathname.indexOf('/school/') >= 0 || pathname.indexOf('/myschool/') >= 0 || pathname.indexOf('homework') >= 0 || pathname.indexOf('materials') >= 0 || pathname.indexOf('datamart') >= 0;
                      if (apiRoute && (!type || /json|text|javascript|octet-stream/i.test(type))) {
                        clone.text().then(function(text) { send(url || response.url, method, response.status, text); }).catch(function() {});
                      }
                    } catch (_) {}
                    return response;
                  });
                };
              }
              var nativeOpen = XMLHttpRequest.prototype.open;
              var nativeSend = XMLHttpRequest.prototype.send;
              XMLHttpRequest.prototype.open = function(method, url) {
                this.__gtUrl = absoluteUrl(url);
                this.__gtMethod = method;
                return nativeOpen.apply(this, arguments);
              };
              XMLHttpRequest.prototype.send = function() {
                this.addEventListener('load', function() {
                  try {
                    var body = this.responseType === 'json' ? JSON.stringify(this.response) : this.responseText;
                    if (typeof body === 'string') send(this.responseURL || this.__gtUrl, this.__gtMethod, this.status, body);
                  } catch (_) {}
                });
                return nativeSend.apply(this, arguments);
              };
            })();
        """.trimIndent()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        try {
            WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)
            store = TrackerStore(this)
            loadPreferences()
            // Clear the WebView session before the first page can start loading.
            if (!persistSession) clearWebSession()
            buildViews()
            runCatching { registerDownloadReceiver() }
                .onFailure { lastStatus = "Загрузки недоступны: ${it.message ?: it.javaClass.simpleName}" }
            if (hasPin()) showPinUnlockDialog() else loadDashboard()
            applyImmersiveMode()
        } catch (error: Throwable) {
            showStartupFailure(error)
        }
    }

    /** Shows a useful recovery screen instead of silently terminating on startup errors. */
    private fun showStartupFailure(error: Throwable) {
        if (startupFailureShown || isFinishing) return
        startupFailureShown = true
        val details = buildString {
            append(error.javaClass.name)
            error.message?.takeIf { it.isNotBlank() }?.let { append("\n").append(it) }
            error.stackTrace.take(12).forEach { append("\n at ").append(it) }
            error.cause?.let { cause -> append("\nПричина: ").append(cause.javaClass.name).append(": ").append(cause.message ?: "") }
        }
        val panel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(24), dp(28), dp(24), dp(28))
            setBackgroundColor(0xFF09090B.toInt())
        }
        panel.addView(TextView(this).apply {
            text = "Не удалось запустить «Мои знания»"
            textSize = 22f
            setTextColor(0xFFF4F4F5.toInt())
        }, LinearLayout.LayoutParams(-1, -2))
        panel.addView(TextView(this).apply {
            text = "Скопируй сведения об ошибке и отправь их для исправления."
            textSize = 14f
            setTextColor(0xFFA1A1AA.toInt())
            setPadding(0, dp(12), 0, dp(16))
        }, LinearLayout.LayoutParams(-1, -2))
        val detailView = TextView(this).apply {
            text = details
            textSize = 11f
            setTextColor(0xFFE4E4E7.toInt())
            setTextIsSelectable(true)
            setPadding(dp(12), dp(12), dp(12), dp(12))
            setBackgroundColor(0xFF18181B.toInt())
        }
        panel.addView(ScrollView(this).apply { addView(detailView) }, LinearLayout.LayoutParams(-1, 0, 1f))
        panel.addView(Button(this).apply {
            text = "Скопировать сведения об ошибке"
            isAllCaps = false
            setOnClickListener {
                val clipboard = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                clipboard.setPrimaryClip(ClipData.newPlainText("Мои знания — ошибка запуска", details))
                Toast.makeText(this@MainActivity, "Сведения скопированы", Toast.LENGTH_SHORT).show()
            }
        }, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(14) })
        panel.addView(Button(this).apply {
            text = "Повторить запуск"
            isAllCaps = false
            setOnClickListener { recreate() }
        }, LinearLayout.LayoutParams(-1, -2))
        setContentView(panel)
        // Keep system bars visible on this recovery screen; immersive-mode failures
        // must not recursively crash the fallback UI.
    }

    private fun loadDashboard() {
        if (!::dashboard.isInitialized) return
        val theme = if (darkTheme) "dark" else "light"
        dashboard.loadUrl("file:///android_asset/index.html?theme=$theme")
    }

    private fun loadPreferences() {
        autoRefreshEnabled = prefs.getBoolean("auto_refresh", false)
        refreshValue = prefs.getInt("refresh_value", 5).coerceIn(1, 3600)
        refreshUnit = prefs.getString("refresh_unit", "мин") ?: "мин"
        persistSession = prefs.getBoolean("persist_session", true)
        darkTheme = prefs.getString("theme", "dark") != "light"
        lastUpdated = prefs.getString("last_updated", "—") ?: "—"
        snapshotRevision = prefs.getLong("snapshot_revision", 0L)
    }

    private fun registerDownloadReceiver() {
        if (downloadReceiverRegistered) return
        val filter = IntentFilter(DownloadManager.ACTION_DOWNLOAD_COMPLETE)
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(downloadReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
        else registerReceiver(downloadReceiver, filter)
        downloadReceiverRegistered = true
    }

    private fun clearWebSession() {
        runCatching {
            CookieManager.getInstance().removeAllCookies(null)
            CookieManager.getInstance().flush()
            WebStorage.getInstance().deleteAllData()
        }
    }

    private fun buildViews() {
        root = FrameLayout(this).apply { setBackgroundColor(0xFF09090B.toInt()) }
        dashboard = createWebView()
        dashboard.addJavascriptInterface(DashboardBridge(), "GradeTrackerApp")
        dashboard.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView?, url: String?) {
                if (url?.startsWith("file:///android_asset/index.html") == true) {
                    runCatching { applyNativeTheme() }
                    runCatching { publishPrefs() }
                    runCatching { publishData() }
                }
            }
        }
        root.addView(dashboard, FrameLayout.LayoutParams(-1, -1))

        portal = createWebView()
        installPortalBridge(portal)
        configurePortalCookies()
        portal.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                val uri = request?.url ?: return false
                if (uri.scheme.equals("http", true)) {
                    val host = uri.host?.lowercase(Locale.ROOT).orEmpty()
                    if (host == "gosuslugi.ru" || host.endsWith(".gosuslugi.ru")) {
                        view?.loadUrl(uri.toString().replaceFirst("http://", "https://"))
                    } else {
                        setStatus("Небезопасный HTTP-переход заблокирован.")
                    }
                    return true
                }
                return false
            }
            override fun onPageStarted(view: WebView?, url: String?, favicon: android.graphics.Bitmap?) {
                // Always install a guarded fallback. The document-start script normally
                // runs first; the JS guard prevents duplicate patching if this callback
                // wins the race on older Android System WebView builds.
                view?.evaluateJavascript(PORTAL_HOOK, null)
            }
            override fun onPageCommitVisible(view: WebView?, url: String?) {
                super.onPageCommitVisible(view, url)
                // Re-attempt after the main document is committed on providers where
                // document-start injection is unavailable. The page-level guard avoids
                // wrapping fetch/XHR more than once.
                if (!documentStartScriptAvailable) view?.evaluateJavascript(PORTAL_HOOK, null)
            }
            override fun onReceivedError(view: WebView?, request: WebResourceRequest?, error: WebResourceError?) {
                super.onReceivedError(view, request, error)
                if (request?.isForMainFrame == true) {
                    val description = error?.description?.toString()?.take(120).orEmpty()
                    setStatus(if (description.isBlank()) "Не удалось загрузить страницу дневника. Проверь интернет-соединение." else "Ошибка загрузки дневника: $description")
                }
            }
            override fun onReceivedHttpError(view: WebView?, request: WebResourceRequest?, errorResponse: android.webkit.WebResourceResponse?) {
                super.onReceivedHttpError(view, request, errorResponse)
                if (request?.isForMainFrame == true && (errorResponse?.statusCode ?: 200) >= 400) {
                    setStatus("Дневник вернул HTTP ${errorResponse?.statusCode ?: "ошибку"}. Проверь авторизацию и попробуй войти снова.")
                }
            }
            override fun onReceivedSslError(view: WebView?, handler: android.webkit.SslErrorHandler?, error: android.net.http.SslError?) {
                handler?.cancel()
                setStatus("Проверка сертификата Госуслуг не пройдена. Проверь дату и время устройства и сеть.")
            }
            override fun onPageFinished(view: WebView?, url: String?) {
                if (syncInProgress) setStatus("Страница дневника загружена. Ожидаю ответы API…")
                else if (view === portal) setStatus("Дневник открыт. Выполни вход, затем вернись в приложение.")
                val pendingName = pendingMaterialName
                if (view === portal && !pendingName.isNullOrBlank()) {
                    materialSearchRunnable?.let(handler::removeCallbacks)
                    materialSearchRunnable = Runnable {
                        if (pendingMaterialName == pendingName && !isFinishing && !isDestroyed) {
                            resolveMaterialByName(pendingName)
                        }
                    }.also { handler.postDelayed(it, 1400L) }
                }
            }
        }
        portalChromeClient = object : WebChromeClient() {
            override fun onJsAlert(view: WebView?, url: String?, message: String?, result: JsResult?): Boolean {
                val jsResult = result ?: return false
                showStyledModal("ДНЕВНИК", "Сообщение", message.orEmpty(), "OK", onPositive = { jsResult.confirm() }, onNegative = { jsResult.cancel() })
                return true
            }
            override fun onJsConfirm(view: WebView?, url: String?, message: String?, result: JsResult?): Boolean {
                val jsResult = result ?: return false
                showStyledModal("ДНЕВНИК", "Подтверждение", message.orEmpty(), "Продолжить", "Отмена",
                    onPositive = { jsResult.confirm() }, onNegative = { jsResult.cancel() })
                return true
            }
            override fun onJsPrompt(view: WebView?, url: String?, message: String?, defaultValue: String?, result: JsPromptResult?): Boolean {
                val jsResult = result ?: return false
                showStyledModal("ДНЕВНИК", "Введите значение", message.orEmpty(), "Продолжить", "Отмена",
                    inputValue = defaultValue.orEmpty(), inputHint = "Значение",
                    onPositive = { jsResult.confirm(it.orEmpty()) }, onNegative = { jsResult.cancel() })
                return true
            }
            override fun onCreateWindow(view: WebView?, isDialog: Boolean, isUserGesture: Boolean, resultMsg: Message?): Boolean {
                val message = resultMsg ?: return false
                val source = view ?: return false
                if (source !== portal && !authPopups.contains(source)) return false
                if (source === portal) {
                    val host = runCatching { Uri.parse(source.url.orEmpty()).host?.lowercase(Locale.ROOT) }.getOrNull().orEmpty()
                    if (host != "gosuslugi.ru" && !host.endsWith(".gosuslugi.ru")) return false
                }
                // A popup can redirect to ESIA and then open a further identity-provider
                // window. Its trust originates from the already verified Gosuslugi page.
                return createPortalPopup(message)
            }
            override fun onCloseWindow(window: WebView?) {
                closePortalPopup(window)
            }
        }
        portal.webChromeClient = portalChromeClient
        portal.setDownloadListener { url, _, contentDisposition, mimeType, _ ->
            downloadFile(url, guessFilename(contentDisposition, url), mimeType ?: "application/octet-stream")
        }

        portalLayer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(0xFF09090B.toInt())
            visibility = View.GONE
        }
        portalBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(14), 0, dp(14), 0)
            setBackgroundColor(0xFF151519.toInt())
        }
        portalBackButton = Button(this).apply {
            text = "‹  В трекер"
            isAllCaps = false
            setTextColor(0xFFF4F4F5.toInt())
            setBackgroundColor(0xFF27272A.toInt())
            setOnClickListener { showDashboard() }
        }
        portalCaption = TextView(this).apply {
            text = "Дневник"
            textSize = 14f
            setTextColor(0xFFE4E4E7.toInt())
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(12), 0, 0, 0)
        }
        portalBar.addView(portalBackButton, LinearLayout.LayoutParams(-2, dp(42)))
        portalBar.addView(portalCaption, LinearLayout.LayoutParams(0, -1, 1f))
        portalLayer.addView(portalBar, LinearLayout.LayoutParams(-1, dp(52)))
        portalLayer.addView(portal, LinearLayout.LayoutParams(-1, 0, 1f))
        root.addView(portalLayer, FrameLayout.LayoutParams(-1, -1))
        setContentView(root)
        applySafeContentInsets()
        applyNativeTheme()
    }

    private fun installPortalBridge(webView: WebView) {
        val allowedOrigins = setOf("https://*.gosuslugi.ru", "https://gosuslugi.ru")
        val secureListenerAvailable = WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)
        if (secureListenerAvailable) {
            runCatching {
                WebViewCompat.addWebMessageListener(webView, "GradeTrackerPortalSecure", allowedOrigins) { _, message, sourceOrigin, isMainFrame, _ ->
                    if (!isMainFrame || !sourceOrigin.scheme.equals("https", true)) return@addWebMessageListener
                    val sourceHost = sourceOrigin.host?.lowercase(Locale.ROOT).orEmpty()
                    if (sourceHost != "gosuslugi.ru" && !sourceHost.endsWith(".gosuslugi.ru")) return@addWebMessageListener
                    val payloadText = message.data ?: return@addWebMessageListener
                    if (payloadText.isBlank() || payloadText.length > MAX_CAPTURE_BYTES + 16_384) return@addWebMessageListener
                    runCatching {
                        val payload = JSONObject(payloadText)
                        onPortalResponse(
                            payload.optString("url"),
                            payload.optString("method", "GET"),
                            payload.optInt("status", 0),
                            payload.optString("body")
                        )
                    }
                }
            }.onFailure {
                runCatching { webView.addJavascriptInterface(PortalBridge(webView), "GradeTrackerPortal") }
                setStatus("Защищённый канал WebView недоступен. Используется резервный канал; обнови Android System WebView, если данные не поступают.")
            }
        } else {
            // Legacy JS bridge is only a fallback. PortalBridge independently checks
            // the current top-level URL and the captured response URL before accepting data.
            runCatching { webView.addJavascriptInterface(PortalBridge(webView), "GradeTrackerPortal") }
            setStatus("Android System WebView устарел: авторизация доступна, но точный перехват данных может не работать. Обнови Android System WebView.")
        }

        // Install before loadUrl: this is required to capture the portal's first API calls.
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            runCatching { WebViewCompat.addDocumentStartJavaScript(webView, PORTAL_HOOK, allowedOrigins) }
                .onFailure {
                    if (webView === portal) documentStartScriptAvailable = false
                    setStatus("Не удалось установить ранний перехват данных. Обнови Android System WebView.")
                }
                .onSuccess { if (webView === portal) documentStartScriptAvailable = true }
        } else if (webView === portal) {
            documentStartScriptAvailable = false
            setStatus("Для синхронизации обнови Android System WebView через Google Play.")
        }
    }

    private fun createPortalPopup(resultMsg: Message): Boolean {
        if (!::portalLayer.isInitialized) return false
        // Keep the parent WebView alive: ESIA and identity providers may open
        // a second popup from the first one during the same authentication flow.
        authPopups.lastOrNull()?.visibility = View.GONE
        if (authPopups.isEmpty()) portal.visibility = View.GONE
        val popup = createWebView()
        installPortalBridge(popup)
        popup.webChromeClient = portalChromeClient
        popup.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                val uri = request?.url ?: return false
                if (uri.scheme.equals("http", true)) {
                    val host = uri.host?.lowercase(Locale.ROOT).orEmpty()
                    if (host == "gosuslugi.ru" || host.endsWith(".gosuslugi.ru")) {
                        view?.loadUrl(uri.toString().replaceFirst("http://", "https://"))
                    } else setStatus("Небезопасный HTTP-переход в окне авторизации заблокирован.")
                    return true
                }
                return false
            }
            override fun onPageStarted(view: WebView?, url: String?, favicon: android.graphics.Bitmap?) {
                if (!WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
                    view?.evaluateJavascript(PORTAL_HOOK, null)
                }
            }
            override fun onPageCommitVisible(view: WebView?, url: String?) {
                super.onPageCommitVisible(view, url)
                if (!WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
                    view?.evaluateJavascript(PORTAL_HOOK, null)
                }
            }
            override fun onReceivedError(view: WebView?, request: WebResourceRequest?, error: WebResourceError?) {
                super.onReceivedError(view, request, error)
                if (request?.isForMainFrame == true) setStatus("Ошибка окна авторизации: ${error?.description ?: "не удалось загрузить страницу"}")
            }
            override fun onReceivedHttpError(view: WebView?, request: WebResourceRequest?, errorResponse: android.webkit.WebResourceResponse?) {
                super.onReceivedHttpError(view, request, errorResponse)
                if (request?.isForMainFrame == true && (errorResponse?.statusCode ?: 200) >= 400) {
                    setStatus("Окно авторизации: HTTP ${errorResponse?.statusCode ?: "ошибка"}. Проверь вход в Госуслуги.")
                }
            }
            override fun onReceivedSslError(view: WebView?, handler: android.webkit.SslErrorHandler?, error: android.net.http.SslError?) {
                handler?.cancel()
                setStatus("Проверка сертификата Госуслуг не пройдена. Подключение остановлено.")
            }
            override fun onPageFinished(view: WebView?, url: String?) {
                CookieManager.getInstance().flush()
                setStatus("Окно авторизации загружено. Заверши вход и вернись в приложение.")
            }
        }
        popup.setDownloadListener { url, _, contentDisposition, mimeType, _ ->
            downloadFile(url, guessFilename(contentDisposition, url), mimeType ?: "application/octet-stream")
        }
        CookieManager.getInstance().setAcceptThirdPartyCookies(popup, false)
        portalLayer.addView(popup, 1, LinearLayout.LayoutParams(-1, 0, 1f))
        authPopups += popup
        val transport = resultMsg.obj as? WebView.WebViewTransport ?: run {
            closePortalPopup(popup)
            return false
        }
        transport.webView = popup
        resultMsg.sendToTarget()
        portalCaption.text = "Авторизация в дневнике"
        setStatus("Открылось окно авторизации. Войди в официальном окне Госуслуг.")
        return true
    }

    private fun closePortalPopup(view: WebView?) {
        val popup = view ?: return
        val wasTop = authPopups.lastOrNull() === popup
        if (!authPopups.remove(popup)) return
        runCatching { portalLayer.removeView(popup) }
        runCatching { popup.removeJavascriptInterface("GradeTrackerPortal") }
        runCatching { popup.stopLoading(); popup.destroy() }
        if (wasTop) {
            val parent = authPopups.lastOrNull()
            if (parent != null) parent.visibility = View.VISIBLE
            else if (::portal.isInitialized) portal.visibility = View.VISIBLE
        }
        CookieManager.getInstance().flush()
        if (authPopups.isEmpty() && !isFinishing && !isDestroyed && ::portal.isInitialized && portal.url?.contains("/school/") == true) {
            handler.postDelayed({ if (!isFinishing && !isDestroyed && authPopups.isEmpty()) portal.reload() }, 450L)
        }
    }

    private fun applyNativeTheme() {
        val bg = if (darkTheme) android.graphics.Color.rgb(2, 2, 2) else android.graphics.Color.rgb(238, 241, 237)
        val surface = if (darkTheme) android.graphics.Color.rgb(10, 10, 10) else android.graphics.Color.rgb(246, 248, 244)
        val text = if (darkTheme) android.graphics.Color.rgb(247, 247, 247) else android.graphics.Color.rgb(23, 25, 29)
        val secondary = if (darkTheme) android.graphics.Color.rgb(146, 146, 146) else android.graphics.Color.rgb(112, 119, 131)
        if (::root.isInitialized) root.setBackgroundColor(bg)
        if (::portalLayer.isInitialized) portalLayer.setBackgroundColor(bg)
        if (::portalBar.isInitialized) portalBar.setBackgroundColor(surface)
        if (::portalBackButton.isInitialized) {
            portalBackButton.setTextColor(text)
            portalBackButton.backgroundTintList = android.content.res.ColorStateList.valueOf(if (darkTheme) 0xFF202020.toInt() else 0xFFE9EEE8.toInt())
        }
        if (::portalCaption.isInitialized) portalCaption.setTextColor(secondary)
        if (::dashboard.isInitialized) dashboard.setBackgroundColor(bg)
        if (::portal.isInitialized) portal.setBackgroundColor(bg)
    }

    /** All app and portal dialogs share the PC product palette and custom layout. */
    private fun showStyledModal(
        eyebrow: String,
        title: String,
        message: String,
        positiveText: String = "OK",
        negativeText: String? = null,
        inputValue: String? = null,
        inputHint: String = "",
        onPositive: (String?) -> Unit,
        onNegative: () -> Unit = {}
    ): Dialog {
        val foreground = if (darkTheme) 0xFFF7F7F7.toInt() else 0xFF17191D.toInt()
        val muted = if (darkTheme) 0xFF929292.toInt() else 0xFF707783.toInt()
        val surface = if (darkTheme) 0xFF080808.toInt() else 0xFFF6F8F4.toInt()
        val line = if (darkTheme) 0xFF353535.toInt() else 0xFFC9CFD8.toInt()
        val accent = if (darkTheme) 0xFFF2F2F2.toInt() else 0xFF17191D.toInt()
        val accentInk = if (darkTheme) 0xFF070707.toInt() else 0xFFF6F8F4.toInt()
        val dialog = Dialog(this)
        val shell = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(22), dp(21), dp(22), dp(18))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                setColor(surface)
                setStroke(dp(1), line)
                cornerRadius = dp(18).toFloat()
            }
            elevation = dp(18).toFloat()
        }
        shell.addView(TextView(this).apply {
            text = eyebrow.uppercase(Locale.ROOT)
            textSize = 9f
            letterSpacing = .16f
            setTextColor(muted)
            typeface = android.graphics.Typeface.DEFAULT_BOLD
        }, LinearLayout.LayoutParams(-1, -2))
        shell.addView(TextView(this).apply {
            text = title
            textSize = 19f
            setTextColor(foreground)
            typeface = android.graphics.Typeface.create("sans-serif", android.graphics.Typeface.BOLD)
            setPadding(0, dp(8), 0, dp(5))
        }, LinearLayout.LayoutParams(-1, -2))
        shell.addView(TextView(this).apply {
            text = message
            textSize = 13f
            setTextColor(muted)
            setLineSpacing(dp(2).toFloat(), 1f)
        }, LinearLayout.LayoutParams(-1, -2))

        val input = if (inputValue != null) EditText(this).apply {
            setSingleLine(true)
            hint = inputHint
            setText(inputValue)
            setTextColor(foreground)
            setHintTextColor(muted)
            textSize = 15f
            background = getDrawable(if (darkTheme) R.drawable.input_background_dark else R.drawable.input_background_light)
            setPadding(dp(13), dp(11), dp(13), dp(11))
        } else null
        if (input != null) shell.addView(input, LinearLayout.LayoutParams(-1, dp(48)).apply { topMargin = dp(14) })

        fun button(label: String, primary: Boolean): Button = Button(this).apply {
            text = label
            isAllCaps = false
            textSize = 13f
            typeface = android.graphics.Typeface.create("sans-serif-medium", android.graphics.Typeface.NORMAL)
            setTextColor(if (primary) accentInk else foreground)
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                setColor(if (primary) accent else if (darkTheme) 0xFF151515.toInt() else 0xFFF6F8F4.toInt())
                setStroke(dp(1), if (primary) accent else line)
                cornerRadius = dp(11).toFloat()
            }
            minHeight = dp(44)
            minimumHeight = dp(44)
            setPadding(dp(8), 0, dp(8), 0)
        }
        val actions = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER }
        if (negativeText != null) {
            actions.addView(button(negativeText, false).apply {
                setOnClickListener { dialog.dismiss(); onNegative() }
            }, LinearLayout.LayoutParams(0, dp(44), 1f).apply { rightMargin = dp(8) })
        }
        actions.addView(button(positiveText, true).apply {
            setOnClickListener { val value = input?.text?.toString(); dialog.dismiss(); onPositive(value) }
        }, LinearLayout.LayoutParams(0, dp(44), 1f))
        shell.addView(actions, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(16) })
        dialog.setContentView(shell)
        dialog.setCancelable(true)
        dialog.setCanceledOnTouchOutside(false)
        dialog.setOnCancelListener { onNegative() }
        dialog.window?.setBackgroundDrawable(ColorDrawable(android.graphics.Color.TRANSPARENT))
        dialog.window?.addFlags(android.view.WindowManager.LayoutParams.FLAG_DIM_BEHIND)
        dialog.window?.setDimAmount(if (darkTheme) .72f else .50f)
        dialog.show()
        dialog.window?.setBackgroundDrawable(ColorDrawable(android.graphics.Color.TRANSPARENT))
        dialog.window?.setLayout(minOf(dp(420), (resources.displayMetrics.widthPixels * .90f).toInt()), android.view.WindowManager.LayoutParams.WRAP_CONTENT)
        if (input != null) {
            dialog.window?.setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
            input.requestFocus()
        }
        return dialog
    }

    private fun themedInput(hintText: String = ""): EditText = EditText(this).apply {
        hint = hintText
        setTextColor(if (darkTheme) 0xFFF4F4F4.toInt() else 0xFF17191D.toInt())
        setHintTextColor(if (darkTheme) 0xFF858585.toInt() else 0xFF707783.toInt())
        background = getDrawable(if (darkTheme) R.drawable.input_background_dark else R.drawable.input_background_light)
        setPadding(dp(13), dp(12), dp(13), dp(12))
        textSize = 16f
    }

    private fun showPinEditorDialog(
        title: String,
        message: String,
        hintText: String,
        allowReset: Boolean = false,
        onSubmit: (String) -> Boolean
    ) {
        val foreground = if (darkTheme) 0xFFF7F7F7.toInt() else 0xFF17191D.toInt()
        val muted = if (darkTheme) 0xFF929292.toInt() else 0xFF707783.toInt()
        val surface = if (darkTheme) 0xFF080808.toInt() else 0xFFF6F8F4.toInt()
        val border = if (darkTheme) 0xFF4A4A4A.toInt() else 0xFFC9CFD8.toInt()
        val inputFill = if (darkTheme) 0xFF070707.toInt() else 0xFFF6F8F4.toInt()
        val accent = if (darkTheme) 0xFFF2F2F2.toInt() else 0xFF17191D.toInt()
        val accentText = if (darkTheme) 0xFF070707.toInt() else 0xFFF6F8F4.toInt()

        val dialog = Dialog(this)
        val shell = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(24), dp(24), dp(22))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                setColor(surface)
                setStroke(dp(1), border)
                cornerRadius = dp(20).toFloat()
            }
            elevation = dp(18).toFloat()
            if (Build.VERSION.SDK_INT >= 28) {
                outlineAmbientShadowColor = if (darkTheme) 0x99FFFFFF.toInt() else 0x55343A42
                outlineSpotShadowColor = if (darkTheme) 0xAA000000.toInt() else 0x55343A42
            }
        }
        shell.addView(TextView(this).apply {
            text = "ЗАЩИТА ДОСТУПА"
            textSize = 10f
            letterSpacing = .13f
            setTextColor(muted)
            typeface = android.graphics.Typeface.DEFAULT_BOLD
        }, LinearLayout.LayoutParams(-1, -2))
        shell.addView(TextView(this).apply {
            text = title
            textSize = 21f
            setTextColor(foreground)
            typeface = android.graphics.Typeface.create("sans-serif", android.graphics.Typeface.BOLD)
            setPadding(0, dp(9), 0, dp(5))
        }, LinearLayout.LayoutParams(-1, -2))
        shell.addView(TextView(this).apply {
            text = message
            textSize = 13f
            setTextColor(muted)
            setLineSpacing(dp(2).toFloat(), 1f)
        }, LinearLayout.LayoutParams(-1, -2))

        val input = EditText(this).apply {
            hint = "••••"
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_VARIATION_PASSWORD
            transformationMethod = PasswordTransformationMethod.getInstance()
            setSingleLine(true)
            filters = arrayOf(android.text.InputFilter.LengthFilter(12))
            gravity = Gravity.CENTER
            textSize = 23f
            letterSpacing = .24f
            setTextColor(foreground)
            setHintTextColor(muted)
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                setColor(inputFill)
                setStroke(dp(1), border)
                cornerRadius = dp(13).toFloat()
            }
            setPadding(dp(14), dp(12), dp(14), dp(12))
        }
        shell.addView(input, LinearLayout.LayoutParams(-1, dp(54)).apply { topMargin = dp(18) })
        val errorView = TextView(this).apply {
            textSize = 11f
            setTextColor(if (darkTheme) 0xFFE18C8C.toInt() else 0xFFB23C3C.toInt())
            visibility = View.GONE
            setPadding(dp(2), dp(7), dp(2), 0)
        }
        shell.addView(errorView, LinearLayout.LayoutParams(-1, -2))

        fun actionButton(label: String, primary: Boolean, danger: Boolean = false): Button = Button(this).apply {
            text = label
            isAllCaps = false
            textSize = 13f
            typeface = android.graphics.Typeface.create("sans-serif-medium", android.graphics.Typeface.NORMAL)
            setTextColor(when { danger -> if (darkTheme) 0xFFE6A0A0.toInt() else 0xFF9B3434.toInt(); primary -> accentText; else -> foreground })
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                setColor(when { danger -> if (darkTheme) 0xFF201010.toInt() else 0xFFFFF1F1.toInt(); primary -> accent; else -> if (darkTheme) 0xFF151515.toInt() else 0xFFF6F8F4.toInt() })
                setStroke(dp(1), when { danger -> if (darkTheme) 0xFF633838.toInt() else 0xFFD9A5A5.toInt(); primary -> accent; else -> border })
                cornerRadius = dp(12).toFloat()
            }
            minHeight = dp(46)
            minimumHeight = dp(46)
            setPadding(dp(8), 0, dp(8), 0)
        }
        val actions = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
        }
        if (!allowReset) {
            actions.addView(actionButton("Отмена", false).apply { setOnClickListener { dialog.dismiss() } },
                LinearLayout.LayoutParams(0, dp(46), 1f).apply { rightMargin = dp(8) })
        }
        val submit = actionButton("Продолжить", true)
        actions.addView(submit, LinearLayout.LayoutParams(0, dp(46), 1f))
        shell.addView(actions, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(16) })

        if (allowReset) {
            shell.addView(actionButton("Забыли PIN? Сбросить PIN и данные", false, danger = true).apply {
                setOnClickListener { dialog.dismiss(); confirmFullReset() }
            }, LinearLayout.LayoutParams(-1, dp(44)).apply { topMargin = dp(9) })
        }

        submit.setOnClickListener {
            val value = input.text?.toString().orEmpty()
            if (value.length !in 4..12 || !value.all(Char::isDigit)) {
                errorView.text = "Введите от 4 до 12 цифр."
                errorView.visibility = View.VISIBLE
            } else if (onSubmit(value)) {
                dialog.dismiss()
            } else {
                errorView.text = "PIN-код неверен или значения не совпадают. Попробуйте ещё раз."
                errorView.visibility = View.VISIBLE
                input.selectAll()
            }
        }
        input.setOnEditorActionListener { _, _, _ -> submit.performClick(); true }

        dialog.setContentView(shell)
        dialog.setCancelable(!allowReset)
        dialog.setCanceledOnTouchOutside(false)
        dialog.window?.setBackgroundDrawable(ColorDrawable(android.graphics.Color.TRANSPARENT))
        dialog.window?.addFlags(android.view.WindowManager.LayoutParams.FLAG_DIM_BEHIND)
        dialog.window?.setDimAmount(if (darkTheme) .72f else .50f)
        dialog.show()
        dialog.window?.setBackgroundDrawable(ColorDrawable(android.graphics.Color.TRANSPARENT))
        val maxWidth = (resources.displayMetrics.widthPixels * .90f).toInt()
        dialog.window?.setLayout(minOf(dp(420), maxWidth), android.view.WindowManager.LayoutParams.WRAP_CONTENT)
        dialog.window?.setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        input.requestFocus()
    }

    private fun createWebView(): WebView = WebView(this).apply {
        setBackgroundColor(0xFF09090B.toInt())
        settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            databaseEnabled = true
            loadsImagesAutomatically = true
            // Some ESIA/portal login flows open a separate window. A custom child
            // WebView is attached to the same authenticated portal layer below.
            javaScriptCanOpenWindowsAutomatically = true
            setSupportMultipleWindows(true)
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            allowFileAccess = true
            allowContentAccess = false
            allowFileAccessFromFileURLs = false
            allowUniversalAccessFromFileURLs = false
        }
        isVerticalScrollBarEnabled = false
        isHorizontalScrollBarEnabled = false
        overScrollMode = View.OVER_SCROLL_NEVER
    }

    private fun configurePortalCookies() {
        runCatching {
            CookieManager.getInstance().setAcceptCookie(true)
            // The working Android login version used first-party cookies only.
            // This avoids changing the established Gosuslugi/ESIA session behaviour.
            CookieManager.getInstance().setAcceptThirdPartyCookies(portal, false)
        }
    }

    private fun applySafeContentInsets() {
        ViewCompat.setOnApplyWindowInsetsListener(root) { view, windowInsets ->
            val safeInsets = windowInsets.getInsetsIgnoringVisibility(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            view.setPadding(
                safeInsets.left,
                safeInsets.top,
                safeInsets.right,
                safeInsets.bottom
            )
            windowInsets
        }
        ViewCompat.requestApplyInsets(root)
    }

    private fun applyImmersiveMode() {
        window.setBackgroundDrawableResource(android.R.color.black)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false)
            window.insetsController?.let { controller ->
                controller.hide(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
                controller.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else {
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = (
                View.SYSTEM_UI_FLAG_FULLSCREEN or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY or View.SYSTEM_UI_FLAG_LAYOUT_STABLE or
                View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
            )
        }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus && !startupFailureShown) runCatching { applyImmersiveMode() }
    }

    private fun openPortal(loginOnly: Boolean) {
        portalVisible = true
        portalLayer.visibility = View.VISIBLE
        dashboard.visibility = View.GONE
        portalCaption.text = if (loginOnly) "Авторизация в дневнике" else "Обновление данных"
        if (loginOnly) {
            portal.loadUrl(MARKS_URL)
            setStatus("Войдите в дневник. Сессия сохраняется на этом устройстве.")
        } else if (!documentStartScriptAvailable) {
            setStatus("Синхронизация не запущена: обнови Android System WebView. Это необходимо для перехвата ответов API до их обработки страницей.")
            portalCaption.text = "Требуется обновить Android System WebView"
        } else startSync()
    }

    private fun startSync() {
        if (syncInProgress) return
        syncInProgress = true
        syncStage = SyncStage.MARKS
        gradeSnapshot.clear()
        homeworkSnapshot.clear()
        homeworkSnapshotSeen = false
        markSnapshotSeen = false
        homeworkPayloads.clear()
        cancelSyncJobs()
        setStatus("Получаю оценки из дневника…")
        portalCaption.text = "Обновление оценок и домашних заданий"
        syncTimeout = Runnable {
            if (syncInProgress) finishSync("Время ожидания полного обновления истекло. Предыдущий набор данных сохранён.")
        }.also { handler.postDelayed(it, 120_000L) }
        portal.loadUrl(MARKS_URL)
    }

    private fun onPortalResponse(url: String, method: String, status: Int, body: String) {
        if (!syncInProgress || status !in 200..299 || body.isBlank() || body.length > MAX_CAPTURE_BYTES) return
        if (method.uppercase(Locale.ROOT) !in setOf("GET", "POST")) return
        captureExecutor.execute {
            val uri = runCatching { URI(url) }.getOrNull() ?: return@execute
            val host = uri.host?.lowercase(Locale.ROOT) ?: return@execute
            if (host != "gosuslugi.ru" && !host.endsWith(".gosuslugi.ru")) return@execute
            val path = uri.path?.lowercase(Locale.ROOT).orEmpty()
            val queryObject = runCatching { Uri.parse(url).getQueryParameter("object")?.lowercase(Locale.ROOT).orEmpty() }.getOrDefault("")
            if (!(path.startsWith("/api/") || path.contains("homework") || path.contains("materials") || path.contains("datamart") || path.contains("/school/"))) return@execute
            if (listOf("/download/", "/file-content/", "/stream/").any(path::contains)) return@execute
            val isMarksCandidate = path == "/api/myschool/v1/datamart" || path.contains("datamart") || queryObject in setOf("mark", "marks", "student_marks", "grades")
            // In the captured real Gosuslugi HAR, /api/myschool/v2/customservices/{student}
            // carries object=homework in the QUERY, not in the path. Do not drop that response.
            val isHomeworkCandidate = path.contains("homework") || path.contains("materials") || queryObject.contains("homework") || isMarksCandidate
            val parsedMarks = if (isMarksCandidate) PortalParser.parseGrades(body) else emptyList()
            val recognizedMarks = isMarksCandidate && PortalParser.looksLikeMarksPayload(body)

            runOnUiThread {
                if (!syncInProgress) return@runOnUiThread
                if (recognizedMarks) {
                    if (parsedMarks.isNotEmpty()) synchronized(gradeSnapshot) { parsedMarks.forEach { gradeSnapshot[it.key] = it } }
                    markSnapshotSeen = true
                    setStatus("Получено записей оценок: ${gradeSnapshot.size}. Перехожу к домашним заданиям…")
                    if (syncStage == SyncStage.MARKS) {
                        transitionToHomework?.let(handler::removeCallbacks)
                        transitionToHomework = Runnable { openHomeworkStage() }.also { handler.postDelayed(it, 1200L) }
                    }
                }

                if (isHomeworkCandidate) {
                    if (body.length <= 4 * 1024 * 1024) {
                        homeworkPayloads.add(url to body)
                        while (homeworkPayloads.size > 60 || homeworkPayloads.sumOf { it.second.length } > 32 * 1024 * 1024) homeworkPayloads.removeAt(0)
                    }
                    val payloads = homeworkPayloads.toList()
                    captureExecutor.execute {
                        val parsedHomework = PortalParser.parseHomeworkResponses(payloads)
                        runOnUiThread {
                            if (!syncInProgress || !parsedHomework.recognized) return@runOnUiThread
                            synchronized(homeworkSnapshot) {
                                homeworkSnapshot.clear()
                                parsedHomework.items.forEach { homeworkSnapshot[it.key] = it }
                            }
                            // A datamart observed during the marks stage is useful
                            // for joining files, but completion is accepted only
                            // after the homework stage has actually been opened.
                            if (syncStage == SyncStage.HOMEWORK) {
                                homeworkSnapshotSeen = true
                                if (parsedHomework.items.isNotEmpty()) setStatus("Получено домашних заданий: ${homeworkSnapshot.size}…")
                                finishHomework?.let(handler::removeCallbacks)
                                finishHomework = Runnable { finishSync("Обновление завершено.") }.also { handler.postDelayed(it, 4_000L) }
                            }
                        }
                    }
                }
            }
        }
    }

    private fun openHomeworkStage() {
        if (!syncInProgress || !markSnapshotSeen) return
        syncStage = SyncStage.HOMEWORK
        setStatus("Оценки получены. Загружаю домашние задания и материалы…")
        portal.loadUrl(HOMEWORK_URL)
    }

    private fun finishSync(message: String) {
        if (!syncInProgress) return
        cancelSyncJobs()
        val grades = synchronized(gradeSnapshot) { gradeSnapshot.values.toList() }
        val homeworks = synchronized(homeworkSnapshot) { homeworkSnapshot.values.toList() }
        // The API envelopes themselves establish a valid snapshot. A recognized
        // empty marks table is still a new account's authoritative empty state;
        // rejecting it would leave the previous account's grades on this device.
        val complete = markSnapshotSeen && homeworkSnapshotSeen
        val finalMessage = if (!complete) {
            "Полный снимок дневника не получен или не прошёл проверку. Предыдущие оценки и задания сохранены."
        } else if (store.replaceSnapshot(grades, homeworks)) {
            snapshotRevision += 1L
            lastUpdated = SimpleDateFormat("dd.MM.yyyy HH:mm", Locale("ru")).format(Date())
            prefs.edit().putLong("snapshot_revision", snapshotRevision).putString("last_updated", lastUpdated).apply()
            "Обновление завершено: набор дневника полностью заменён. Оценок: ${grades.size}, заданий: ${homeworks.size}."
        } else {
            "Не удалось атомарно сохранить новый набор. Предыдущие оценки и задания оставлены без изменений."
        }
        syncInProgress = false
        syncStage = SyncStage.IDLE
        synchronized(gradeSnapshot) { gradeSnapshot.clear() }
        synchronized(homeworkSnapshot) { homeworkSnapshot.clear() }
        homeworkPayloads.clear()
        setStatus(finalMessage)
        showDashboard()
        scheduleAutoRefresh()
    }

    private fun cancelSyncJobs() {
        syncTimeout?.let(handler::removeCallbacks); syncTimeout = null
        transitionToHomework?.let(handler::removeCallbacks); transitionToHomework = null
        finishHomework?.let(handler::removeCallbacks); finishHomework = null
    }

    private fun showDashboard() {
        while (authPopups.isNotEmpty()) closePortalPopup(authPopups.last())
        portalVisible = false
        portalLayer.visibility = View.GONE
        dashboard.visibility = View.VISIBLE
        publishData()
        if (syncInProgress && !portal.url.isNullOrBlank()) {
            // Leaving the portal screen does not cancel the authenticated WebView session.
            setStatus("Ожидание данных продолжается в фоне страницы дневника…")
        }
    }

    private fun publishData() {
        if (!::dashboard.isInitialized || !::store.isInitialized || startupFailureShown) return
        val data = runCatching { store.dashboardJson(lastStatus, lastUpdated).put("snapshotRevision", snapshotRevision).toString() }
            .getOrElse {
                lastStatus = "Не удалось прочитать локальную базу: ${it.message ?: it.javaClass.simpleName}"
                return
            }
        runCatching { dashboard.evaluateJavascript("window.onAppData && window.onAppData($data)", null) }
    }

    private fun setStatus(message: String) {
        lastStatus = message.take(500)
        runOnUiThread { publishData() }
    }

    private fun publishPrefs() {
        if (!::dashboard.isInitialized) return
        val json = JSONObject().put("autoRefresh", autoRefreshEnabled)
            .put("refreshValue", refreshValue).put("refreshUnit", refreshUnit)
            .put("persistSession", persistSession).put("pinEnabled", hasPin())
            .put("theme", if (darkTheme) "dark" else "light").toString()
        dashboard.evaluateJavascript("window.onPrefs && window.onPrefs($json)", null)
    }

    private fun saveAutoRefresh(enabled: Boolean, value: Int, unit: String) {
        autoRefreshEnabled = enabled
        refreshUnit = if (unit == "сек") "сек" else "мин"
        refreshValue = value.coerceIn(if (refreshUnit == "сек") 15 else 1, 3600)
        prefs.edit().putBoolean("auto_refresh", autoRefreshEnabled)
            .putInt("refresh_value", refreshValue).putString("refresh_unit", refreshUnit).apply()
        scheduleAutoRefresh()
        publishPrefs()
    }

    private fun scheduleAutoRefresh() {
        autoRefreshRunnable?.let(handler::removeCallbacks)
        autoRefreshRunnable = null
        if (!autoRefreshEnabled || startupFailureShown || isFinishing || isDestroyed) return
        val delay = refreshValue.toLong() * if (refreshUnit == "сек") 1_000L else 60_000L
        autoRefreshRunnable = Runnable {
            if (autoRefreshEnabled && !syncInProgress && !portalVisible && !isFinishing) {
                openPortal(loginOnly = false)
            }
            scheduleAutoRefresh()
        }.also { handler.postDelayed(it, delay.coerceAtLeast(15_000L)) }
    }

    private fun openAttachmentInPortal(source: Pair<String, String>?) {
        val originalUrl = source?.first?.takeIf(String::isNotBlank)
        if (originalUrl == null) return
        portalVisible = true
        portalLayer.visibility = View.VISIBLE
        dashboard.visibility = View.GONE
        portalCaption.text = source.second.ifBlank { "Материал дневника" }
        portal.loadUrl(originalUrl)
    }

    private fun downloadFile(rawUrl: String, filename: String, mime: String) {
        runOnUiThread {
            if (Build.VERSION.SDK_INT in 23..28 && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
                pendingDownload = Triple(rawUrl, filename, mime)
                requestPermissions(arrayOf(Manifest.permission.WRITE_EXTERNAL_STORAGE), 4103)
                return@runOnUiThread
            }
            val uri = runCatching { Uri.parse(rawUrl) }.getOrNull()
            val host = uri?.host?.lowercase(Locale.ROOT).orEmpty()
            if (uri == null || uri.scheme != "https" || host.isBlank() || uri.userInfo != null) {
                Toast.makeText(this, "Разрешены только безопасные HTTPS-ссылки.", Toast.LENGTH_LONG).show()
                return@runOnUiThread
            }
            runCatching {
                val safeName = filename.substringAfterLast('/').replace(Regex("[^\\p{L}\\p{N}._ -]"), "_").take(120).ifBlank { "Вложение" }
                val request = DownloadManager.Request(uri)
                val cookie = CookieManager.getInstance().getCookie(rawUrl)
                if (!cookie.isNullOrBlank()) request.addRequestHeader("Cookie", cookie)
                request.addRequestHeader("User-Agent", portal.settings.userAgentString)
                if (host == "gosuslugi.ru" || host.endsWith(".gosuslugi.ru")) {
                    request.addRequestHeader("Referer", portal.url ?: HOMEWORK_URL)
                }
                val extension = safeName.substringAfterLast('.', "").lowercase(Locale.ROOT)
                val inferredMime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(extension)
                request.setMimeType(if (mime == "application/octet-stream") inferredMime ?: mime else mime)
                request.setTitle(safeName)
                request.setDescription("Мои знания · загрузка вложения")
                request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, "MoiZnaniya/$safeName")
                val manager = getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager
                val downloadId = manager.enqueue(request)
                downloadSources[downloadId] = rawUrl to filename
                Toast.makeText(this, "Загрузка добавлена: $filename", Toast.LENGTH_LONG).show()
            }.onFailure { Toast.makeText(this, "Не удалось начать загрузку: ${it.message}", Toast.LENGTH_LONG).show() }
        }
    }

    private fun downloadByName(filename: String) {
        runOnUiThread {
            val name = filename.trim().take(180)
            if (name.isBlank()) return@runOnUiThread
            val currentUrl = portal.url.orEmpty()
            val isHomeworkPage = runCatching { Uri.parse(currentUrl).path.orEmpty().contains("homework", true) }.getOrDefault(false)
            if (currentUrl.isBlank() || !isHomeworkPage) {
                pendingMaterialName = name
                portalVisible = true
                portalLayer.visibility = View.VISIBLE
                dashboard.visibility = View.GONE
                portalCaption.text = "Поиск материала в дневнике"
                portal.loadUrl(HOMEWORK_URL)
                Toast.makeText(this, "Открываю авторизованный дневник для поиска материала…", Toast.LENGTH_SHORT).show()
                return@runOnUiThread
            }
            resolveMaterialByName(name)
        }
    }

    private fun resolveMaterialByName(filename: String) {
        val quoted = JSONObject.quote(filename)
        val script = """(function(){try{var wanted=$quoted;var norm=function(s){try{s=decodeURIComponent(s)}catch(e){}return String(s||'').replace(/\\/g,'/').split('/').pop().normalize('NFKC').toLowerCase().replace(/ё/g,'е').replace(/\s+/g,' ').trim()};var w=norm(wanted);var nodes=[].slice.call(document.querySelectorAll('a,button,[role=button]'));var el=nodes.find(function(x){return norm(x.textContent)===w||norm(x.getAttribute('download')||'')===w||norm(x.getAttribute('aria-label')||'')===w||norm(x.href||'')===w});if(!el)return '';var href=el.href||el.getAttribute('href')||'';if(href){var u=new URL(href,location.href);if(u.protocol==='https:')return u.href}el.click();return '__CLICKED__'}catch(e){return ''}})()"""
        portal.evaluateJavascript(script) { result ->
            if (pendingMaterialName == filename) pendingMaterialName = null
            materialSearchRunnable?.let(handler::removeCallbacks); materialSearchRunnable = null
            val resolved = runCatching { org.json.JSONTokener(result).nextValue() as? String }.getOrNull().orEmpty()
            when {
                resolved.startsWith("https://", true) -> downloadFile(resolved, filename, "application/octet-stream")
                resolved == "__CLICKED__" -> Toast.makeText(this, "Запрошена загрузка «$filename» через дневник.", Toast.LENGTH_LONG).show()
                else -> Toast.makeText(this, "Ссылка на «$filename» не найдена на странице домашних заданий. Ничего не скачано.", Toast.LENGTH_LONG).show()
            }
        }
    }

    private fun guessFilename(disposition: String?, url: String): String {
        val fromDisposition = Regex("""filename\*?=(?:UTF-8''|\")?([^;\"]+)""", RegexOption.IGNORE_CASE)
            .find(disposition.orEmpty())?.groupValues?.getOrNull(1)
        val fromUrl = runCatching { Uri.parse(url).lastPathSegment }.getOrNull()
        val raw = (fromDisposition ?: fromUrl ?: "Вложение").substringAfterLast('/').trim()
        return raw.replace(Regex("[^\\p{L}\\p{N}._ -]"), "_").take(120).ifBlank { "Вложение" }
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    override fun onBackPressed() {
        if (!::dashboard.isInitialized || !::portal.isInitialized) {
            super.onBackPressed()
            return
        }
        if (portalVisible) {
            val popup = authPopups.lastOrNull()
            if (popup != null) {
                if (popup.canGoBack()) popup.goBack() else closePortalPopup(popup)
            } else if (portal.canGoBack()) portal.goBack() else showDashboard()
            return
        }
        // The dashboard SPA writes tab/detail states into WebView history. Going back
        // changes the visible app page instead of finishing the Android Activity.
        if (dashboard.canGoBack()) {
            dashboard.goBack()
            return
        }
        val now = System.currentTimeMillis()
        if (now - lastBackPressed < 1800L) {
            super.onBackPressed()
        } else {
            lastBackPressed = now
            Toast.makeText(this, "Нажмите ещё раз, чтобы выйти", Toast.LENGTH_SHORT).show()
        }
    }

    override fun onPause() {
        autoRefreshRunnable?.let(handler::removeCallbacks)
        autoRefreshRunnable = null
        if (::dashboard.isInitialized) dashboard.onPause()
        if (::portal.isInitialized) portal.onPause()
        authPopups.toList().forEach { runCatching { it.onPause() } }
        if (::dashboard.isInitialized && ::portal.isInitialized) {
            if (!persistSession) clearWebSession() else CookieManager.getInstance().flush()
        }
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        if (::dashboard.isInitialized) dashboard.onResume()
        if (::portal.isInitialized) portal.onResume()
        authPopups.toList().forEach { runCatching { it.onResume() } }
        if (!startupFailureShown) runCatching { applyImmersiveMode() }
        if (!startupFailureShown && ::dashboard.isInitialized && ::portal.isInitialized) scheduleAutoRefresh()
    }

    override fun onDestroy() {
        cancelSyncJobs()
        materialSearchRunnable?.let(handler::removeCallbacks)
        materialSearchRunnable = null
        pendingMaterialName = null
        autoRefreshRunnable?.let(handler::removeCallbacks)
        if (downloadReceiverRegistered) runCatching { unregisterReceiver(downloadReceiver) }
        if (::dashboard.isInitialized) {
            runCatching { dashboard.removeJavascriptInterface("GradeTrackerApp") }
            runCatching { dashboard.stopLoading(); dashboard.destroy() }
        }
        authPopups.toList().forEach { popup ->
            runCatching { popup.removeJavascriptInterface("GradeTrackerPortal") }
            runCatching { popup.stopLoading(); popup.destroy() }
            runCatching { if (::portalLayer.isInitialized) portalLayer.removeView(popup) }
        }
        authPopups.clear()
        if (::portal.isInitialized) {
            runCatching { portal.removeJavascriptInterface("GradeTrackerPortal") }
            runCatching { portal.stopLoading(); portal.destroy() }
        }
        if (::store.isInitialized) runCatching { store.close() }
        captureExecutor.shutdownNow()
        super.onDestroy()
    }

    private fun hasPin(): Boolean = !prefs.getString("pin_hash", null).isNullOrBlank()

    private fun pinHash(pin: String, salt: ByteArray): ByteArray {
        val spec = PBEKeySpec(pin.toCharArray(), salt, 310_000, 256)
        return try { SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).encoded }
        finally { spec.clearPassword() }
    }

    private fun verifyPin(pin: String): Boolean {
        val saltText = prefs.getString("pin_salt", null) ?: return false
        val hashText = prefs.getString("pin_hash", null) ?: return false
        return runCatching {
            val salt = android.util.Base64.decode(saltText, android.util.Base64.NO_WRAP)
            val expected = android.util.Base64.decode(hashText, android.util.Base64.NO_WRAP)
            MessageDigest.isEqual(expected, pinHash(pin, salt))
        }.getOrDefault(false)
    }

    private fun promptPin(title: String, message: String, onValid: (String) -> Unit, allowReset: Boolean = false) {
        showPinEditorDialog(title, message, "PIN-код", allowReset) { value -> onValid(value); true }
    }

    private fun showPinUnlockDialog() {
        showPinEditorDialog("«Мои знания» заблокировано", "Введите PIN-код для доступа к данным", "PIN-код", allowReset = true) { pin ->
            if (verifyPin(pin)) {
                loadDashboard()
                true
            } else {
                false
            }
        }
    }

    private fun setPinFlow() {
        if (hasPin()) {
            showPinEditorDialog("Текущий PIN", "Введите действующий код перед его изменением", "Текущий PIN") { current ->
                if (verifyPin(current)) { showNewPinDialog(); true }
                else false
            }
        } else showNewPinDialog()
    }

    private fun showNewPinDialog() {
        showPinEditorDialog("Установить PIN-код", "Код от 4 до 12 цифр. Он блокирует интерфейс, но не шифрует локальную базу.", "Новый PIN (4–12 цифр)") { pin ->
            showPinEditorDialog("Подтверждение PIN", "Повтори новый код", "Повторите PIN") { second ->
                if (second != pin) {
                    false
                } else {
                    val salt = ByteArray(16).also { SecureRandom().nextBytes(it) }
                    val hash = pinHash(pin, salt)
                    prefs.edit().putString("pin_salt", android.util.Base64.encodeToString(salt, android.util.Base64.NO_WRAP))
                        .putString("pin_hash", android.util.Base64.encodeToString(hash, android.util.Base64.NO_WRAP)).apply()
                    Toast.makeText(this, "PIN установлен", Toast.LENGTH_SHORT).show()
                    publishPrefs()
                    true
                }
            }
            true
        }
    }

    private fun removePinFlow() {
        if (!hasPin()) { Toast.makeText(this, "PIN не установлен", Toast.LENGTH_SHORT).show(); return }
        showPinEditorDialog("Отключить PIN", "Введите действующий PIN. Оценки, задания и сессия останутся на месте.", "Текущий PIN") { value ->
            if (!verifyPin(value)) {
                false
            } else {
                prefs.edit().remove("pin_hash").remove("pin_salt").apply()
                publishPrefs()
                Toast.makeText(this, "PIN отключён. Данные сохранены.", Toast.LENGTH_SHORT).show()
                true
            }
        }
    }

    private fun confirmFullReset() {
        showStyledModal(
            "МОИ ЗНАНИЯ", "Полный сброс приложения?",
            "Будут удалены оценки, домашние задания, настройки, PIN и авторизация Госуслуг. После сброса потребуется войти в дневник заново.",
            positiveText = "Сбросить всё", negativeText = "Отмена",
            onPositive = {
                cancelSyncJobs()
                syncInProgress = false
                syncStage = SyncStage.IDLE
                gradeSnapshot.clear(); homeworkSnapshot.clear(); homeworkPayloads.clear()
                runCatching { store.clearAll() }
                clearWebSession()
                prefs.edit().clear().apply()
                autoRefreshEnabled = false; refreshValue = 5; refreshUnit = "мин"
                persistSession = true; darkTheme = true; lastUpdated = "—"
                snapshotRevision += 1L
                prefs.edit().putLong("snapshot_revision", snapshotRevision).putString("theme", "dark").putBoolean("persist_session", true).apply()
                applyNativeTheme()
                loadDashboard()
                setStatus("Приложение сброшено. Подключи дневник заново.")
            }
        )
    }

    private fun chooseImportFiles() {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE); type = "*/*"
            putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
            putExtra(Intent.EXTRA_MIME_TYPES, arrayOf("application/json", "application/har+json", "text/plain", "application/octet-stream"))
        }
        startActivityForResult(intent, REQUEST_IMPORT)
    }

    private fun chooseCsvExport() {
        val intent = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE); type = "text/csv"
            putExtra(Intent.EXTRA_TITLE, "Оценки.csv")
        }
        startActivityForResult(intent, REQUEST_EXPORT)
    }

    @Deprecated("Uses the platform permission callback for API 23 compatibility")
    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 4103) {
            val pending = pendingDownload
            pendingDownload = null
            if (grantResults.firstOrNull() == android.content.pm.PackageManager.PERMISSION_GRANTED && pending != null) {
                downloadFile(pending.first, pending.second, pending.third)
            } else Toast.makeText(this, "Без разрешения Android не может сохранить файл в общую папку Загрузки.", Toast.LENGTH_LONG).show()
        }
    }

    @Deprecated("Uses the platform document picker for API 23 compatibility")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (resultCode != RESULT_OK || data == null) return
        if (requestCode == REQUEST_IMPORT) {
            val uris = mutableListOf<Uri>()
            data.clipData?.let { clip -> for (i in 0 until clip.itemCount) clip.getItemAt(i).uri?.let(uris::add) }
            if (uris.isEmpty()) data.data?.let(uris::add)
            if (uris.isEmpty()) return
            captureExecutor.execute {
                val allGrades = LinkedHashMap<String, GradeItem>()
                val allHomework = LinkedHashMap<String, HomeworkItem>()
                var parsedFiles = 0
                val errors = mutableListOf<String>()
                uris.forEach { uri ->
                    try {
                        val text = contentResolver.openInputStream(uri)?.use { input ->
                            val output = java.io.ByteArrayOutputStream()
                            val buffer = ByteArray(32 * 1024)
                            var total = 0
                            while (true) {
                                val read = input.read(buffer)
                                if (read < 0) break
                                total += read
                                if (total > 64 * 1024 * 1024) throw IllegalArgumentException("Файл слишком большой (лимит 64 МБ)")
                                output.write(buffer, 0, read)
                            }
                            output.toByteArray().toString(StandardCharsets.UTF_8).removePrefix("\uFEFF")
                        } ?: throw IllegalArgumentException("Не удалось прочитать файл")
                        val result = PortalParser.parseImportedText(text)
                        if (result.grades.isNotEmpty() || result.homework.isNotEmpty()) parsedFiles++
                        result.grades.forEach { allGrades[it.key] = it }
                        result.homework.forEach { allHomework[it.key] = it }
                    } catch (e: Exception) { errors += (e.message ?: "Ошибка импорта").take(150) }
                }
                val counts = if (parsedFiles > 0) runCatching { store.mergeImported(allGrades.values.toList(), allHomework.values.toList()) }.getOrElse { -1 to -1 } else -1 to -1
                runOnUiThread {
                    if (counts.first >= 0) {
                        snapshotRevision += 1L
                        prefs.edit().putLong("snapshot_revision", snapshotRevision).apply()
                    }
                    val status = if (counts.first >= 0) "Импорт завершён. Оценок: ${counts.first}, заданий: ${counts.second}." else "Не найдено пригодных данных для импорта; база не изменена."
                    setStatus(status + if (errors.isNotEmpty()) " Ошибки: ${errors.take(3).joinToString("; ")}" else "")
                    publishData()
                }
            }
        } else if (requestCode == REQUEST_EXPORT) {
            val uri = data.data ?: return
            captureExecutor.execute {
                val csv = buildString {
                    append("\uFEFFДата;Предмет;Тема;Оценка;Дополнительная оценка;Вес;Вид работы\r\n")
                    store.grades().forEach { g ->
                        val row = listOf(g.date, g.subject, g.topic, g.value.toString(), g.secondValue?.toString().orEmpty(), g.weight?.toString().orEmpty(), g.workKind.ifBlank { g.workType })
                        append(row.joinToString(";") { "\"${it.replace("\"", "\"\"")}\"" }).append("\r\n")
                    }
                }
                val result = runCatching { contentResolver.openOutputStream(uri)?.use { it.write(csv.toByteArray(StandardCharsets.UTF_8)) } ?: error("Не удалось открыть файл") }
                runOnUiThread { setStatus(if (result.isSuccess) "Экспорт CSV завершён." else "Ошибка экспорта: ${result.exceptionOrNull()?.message}") }
            }
        }
    }

    private inner class DashboardBridge {
        @JavascriptInterface fun login() = runOnUiThread { openPortal(loginOnly = true) }
        @JavascriptInterface fun sync() = runOnUiThread { openPortal(loginOnly = false) }
        @JavascriptInterface fun backToDashboard() = runOnUiThread { showDashboard() }
        @JavascriptInterface fun setTheme(value: String) = runOnUiThread {
            val nextDark = value != "light"
            if (darkTheme != nextDark) {
                darkTheme = nextDark
                prefs.edit().putString("theme", if (darkTheme) "dark" else "light").apply()
                applyNativeTheme()
            }
            // The page already applied and persisted the requested theme. Do not send
            // preferences back from this callback: that created a theme feedback loop.
            
        }
        @JavascriptInterface fun download(url: String, filename: String) = downloadFile(url, filename.ifBlank { guessFilename(null, url) }, "application/octet-stream")
        @JavascriptInterface fun downloadByName(filename: String) = this@MainActivity.downloadByName(filename)
        @JavascriptInterface fun openLink(rawUrl: String) = runOnUiThread {
            val uri = runCatching { Uri.parse(rawUrl) }.getOrNull()
            if (uri?.scheme == "https" && !uri.host.isNullOrBlank() && uri.userInfo == null) {
                portalVisible = true
                portalLayer.visibility = View.VISIBLE
                dashboard.visibility = View.GONE
                portalCaption.text = "Материал дневника"
                portal.loadUrl(uri.toString())
            } else Toast.makeText(this@MainActivity, "Разрешены только безопасные HTTPS-ссылки.", Toast.LENGTH_LONG).show()
        }
        @JavascriptInterface fun checkAppUpdates() = runOnUiThread {
            GitHubUpdateController.checkForUpdatesManually(this@MainActivity) { message ->
                if (::dashboard.isInitialized && !isFinishing && !isDestroyed) {
                    dashboard.evaluateJavascript(
                        "window.onUpdateCheckResult && window.onUpdateCheckResult(${JSONObject.quote(message)})",
                        null
                    )
                }
            }
        }
        @JavascriptInterface fun getPrefs() = runOnUiThread { publishPrefs() }
        @JavascriptInterface fun saveAutoRefresh(enabled: Boolean, value: Int, unit: String) = runOnUiThread { this@MainActivity.saveAutoRefresh(enabled, value, unit) }
        @JavascriptInterface fun setPersistSession(enabled: Boolean) = runOnUiThread {
            persistSession = enabled
            prefs.edit().putBoolean("persist_session", enabled).apply()
            if (!enabled) clearWebSession()
            publishPrefs()
        }
        @JavascriptInterface fun setPin() = runOnUiThread { setPinFlow() }
        @JavascriptInterface fun removePin() = runOnUiThread { removePinFlow() }
        @JavascriptInterface fun importData() = runOnUiThread { chooseImportFiles() }
        @JavascriptInterface fun exportCsv() = runOnUiThread { chooseCsvExport() }
        @JavascriptInterface fun clearData() = runOnUiThread {
            showStyledModal(
                "МОИ ЗНАНИЯ", "Очистить локальные данные?",
                "Все сохранённые оценки и домашние задания будут удалены с этого устройства. Сессия Госуслуг и настройки останутся.",
                positiveText = "Очистить", negativeText = "Отмена",
                onPositive = {
                    store.clearAll()
                    snapshotRevision += 1L
                    lastUpdated = "—"
                    prefs.edit().putLong("snapshot_revision", snapshotRevision).remove("last_updated").apply()
                    setStatus("Локальные данные очищены.")
                    publishData()
                }
            )
        }
    }

    private inner class PortalBridge(private val sourceWebView: WebView) {
        @JavascriptInterface fun onResponse(url: String, method: String, status: Int, body: String) {
            // Legacy JS bridge has no origin metadata. Bind it to the WebView's
            // current top-level URL as an additional origin check before accepting data.
            val sourceUri = runCatching { Uri.parse(sourceWebView.url.orEmpty()) }.getOrNull() ?: return
            val sourceHost = sourceUri.host?.lowercase(Locale.ROOT).orEmpty()
            if (sourceUri.scheme != "https" || (sourceHost != "gosuslugi.ru" && !sourceHost.endsWith(".gosuslugi.ru"))) return
            onPortalResponse(url, method, status, body)
        }
    }
}

# JavaScript bridge methods are annotated with @JavascriptInterface and must be retained.
-keepclassmembers class ru.schoolmarks.mobile.MainActivity$* {
    @android.webkit.JavascriptInterface <methods>;
}

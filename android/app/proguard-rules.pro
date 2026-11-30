# The WebView calls the bridge by name from JavaScript, so R8 must not rename or drop it.
-keepclassmembers class app.nativemirror.shell.MirrorBridge {
    public *;
}
-keepattributes JavascriptInterface

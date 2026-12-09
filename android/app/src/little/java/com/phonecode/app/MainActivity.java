package com.phonecode.app;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.graphics.Bitmap;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.speech.RecognizerIntent;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.JsResult;
import android.webkit.PermissionRequest;
import android.webkit.SslErrorHandler;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.security.cert.X509Certificate;

/** Mostra o PhoneCóde do computador em tela cheia, confiando somente no certificado fixado no QR. */
public class MainActivity extends Activity {
    private static volatile boolean visible = false;
    private static final int REQUEST_NOTIFICATIONS = 42;
    private static final int REQUEST_VOICE = 43;

    /** O serviço de avisos só notifica quando o app não está na tela. */
    static boolean isVisible() {
        return visible;
    }

    private WebView web;
    private LinearLayout errorBox;
    private TextView errorText;
    private Prefs.Saved saved;
    private X509Certificate ca;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (!loadPairing()) {
            startActivity(new Intent(this, ConnectActivity.class));
            finish();
            return;
        }
        buildScreen();
        CrashLog.showIfAny(this);
        loadStartUrl(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (web == null) {
            return;
        }
        if (loadPairing()) {
            loadStartUrl(intent);
        }
    }

    private boolean loadPairing() {
        Prefs.Saved found = Prefs.load(this);
        if (found == null) {
            return false;
        }
        try {
            ca = PinnedCerts.parse(found.caDer);
            PinnedCerts.checkCa(ca, found.fingerprint);
        } catch (Exception e) {
            Prefs.clear(this);
            return false;
        }
        saved = found;
        return true;
    }

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    private void buildScreen() {
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Ui.BG);

        web = new WebView(this);
        web.setBackgroundColor(Ui.BG);
        root.addView(web, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        errorBox = Ui.column(this);
        errorBox.addView(Ui.title(this, I18n.t("Não consegui abrir o PhoneCóde")));
        errorText = Ui.body(this, "");
        errorBox.addView(errorText);
        errorBox.addView(Ui.button(this, I18n.t("Tentar de novo"), true, v -> {
            hideError();
            web.loadUrl(saved.origin() + "/");
        }));
        errorBox.addView(Ui.button(this, I18n.t("Escanear QR do computador"), false, v -> openScanner()));
        errorBox.setVisibility(View.GONE);
        root.addView(errorBox, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        setContentView(root);

        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setSupportMultipleWindows(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setUserAgentString(settings.getUserAgentString() + " PhoneCodeApp/" + versionName());
        // Segue o tamanho de letra escolhido nas configurações do Android (o WebView não faz isso sozinho).
        settings.setTextZoom(Math.round(getResources().getConfiguration().fontScale * 100));

        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(web, false);

        web.addJavascriptInterface(new Bridge(), "PhoneCodeApp");
        web.setWebViewClient(new PinnedClient());
        web.setWebChromeClient(new DialogsClient());
    }

    private void loadStartUrl(Intent intent) {
        hideError();
        String code = intent == null ? null : intent.getStringExtra(ConnectActivity.EXTRA_PAIR_CODE);
        if (code != null) {
            // O código é de uso único; apagamos do Intent para não repetir ao girar a tela.
            intent.removeExtra(ConnectActivity.EXTRA_PAIR_CODE);
            web.loadUrl(saved.origin() + "/pair#" + code + "&auto=1&name=" + Uri.encode(deviceName()));
        } else {
            web.loadUrl(saved.origin() + "/");
        }
    }

    private void openScanner() {
        Intent intent = new Intent(this, ConnectActivity.class);
        intent.putExtra(ConnectActivity.EXTRA_AUTO_SCAN, true);
        startActivity(intent);
    }

    private String deviceName() {
        String model = Build.MODEL == null ? "" : Build.MODEL.trim();
        return model.isEmpty() ? I18n.t("Celular Android") : model;
    }

    private String versionName() {
        try {
            PackageInfo info = getPackageManager().getPackageInfo(getPackageName(), 0);
            return info.versionName == null ? "0" : info.versionName;
        } catch (Exception e) {
            return "0";
        }
    }

    private boolean isSameOrigin(Uri uri) {
        return uri != null
                && "https".equalsIgnoreCase(uri.getScheme())
                && saved.host.equals(uri.getHost())
                && uri.getPort() == saved.port;
    }

    private void showError(String message) {
        errorText.setText(message);
        errorBox.setVisibility(View.VISIBLE);
        web.setVisibility(View.INVISIBLE);
    }

    private void hideError() {
        errorBox.setVisibility(View.GONE);
        web.setVisibility(View.VISIBLE);
    }

    @Override
    public void onBackPressed() {
        if (errorBox.getVisibility() == View.VISIBLE) {
            moveTaskToBack(true);
        } else if (web != null && web.canGoBack()) {
            web.goBack();
        } else {
            moveTaskToBack(true);
        }
    }

    @Override
    protected void onStart() {
        super.onStart();
        visible = true;
        if (Prefs.notificationsEnabled(this) && hasNotificationPermission()) {
            WatchService.start(this);
        }
    }

    @Override
    protected void onStop() {
        visible = false;
        super.onStop();
    }

    @Override
    protected void onResume() {
        super.onResume();
        AppUpdater.autoCheck(this);
    }

    @Override
    protected void onPause() {
        CookieManager.getInstance().flush();
        super.onPause();
    }

    private boolean hasNotificationPermission() {
        return Build.VERSION.SDK_INT < 33
                || checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)
                == android.content.pm.PackageManager.PERMISSION_GRANTED;
    }

    private void enableNotifications() {
        Prefs.setNotificationsEnabled(this, true);
        WatchService.start(this);
        tellPage("on");
    }

    private void tellPage(String state) {
        if (web != null) {
            web.evaluateJavascript("window.__phoneCodeNotify && window.__phoneCodeNotify('" + state + "')", null);
        }
    }

    /** Abre o reconhecimento de fala do próprio Android; o texto volta para a caixa de mensagem. */
    private void startVoiceInput() {
        Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, java.util.Locale.getDefault().toLanguageTag());
        intent.putExtra(RecognizerIntent.EXTRA_PROMPT, "Fale sua mensagem para o Codex");
        intent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
        try {
            startActivityForResult(intent, REQUEST_VOICE);
        } catch (android.content.ActivityNotFoundException e) {
            sendVoiceResult(null, "unavailable");
        }
    }

    private void sendVoiceResult(String text, String problem) {
        if (web == null) {
            return;
        }
        String js = "window.__phoneCodeVoice && window.__phoneCodeVoice("
                + (text == null ? "null" : org.json.JSONObject.quote(text)) + ", "
                + (problem == null ? "null" : org.json.JSONObject.quote(problem)) + ")";
        web.evaluateJavascript(js, null);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQUEST_VOICE) {
            String text = null;
            if (resultCode == RESULT_OK && data != null) {
                java.util.ArrayList<String> results = data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
                if (results != null && !results.isEmpty()) {
                    text = results.get(0);
                }
            }
            sendVoiceResult(text, null);
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != REQUEST_NOTIFICATIONS) {
            return;
        }
        if (grantResults.length > 0 && grantResults[0] == android.content.pm.PackageManager.PERMISSION_GRANTED) {
            enableNotifications();
        } else {
            tellPage("denied");
        }
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.destroy();
        }
        super.onDestroy();
    }

    /** Aceita o certificado do servidor somente se ele foi emitido pela CA fixada no QR, para este IP. */
    private final class PinnedClient extends WebViewClient {
        @Override
        public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) {
            try {
                X509Certificate leaf = error.getCertificate().getX509Certificate();
                Uri url = Uri.parse(error.getUrl());
                if (leaf != null && isSameOrigin(url)) {
                    PinnedCerts.checkLeaf(leaf, ca, saved.host);
                    handler.proceed();
                    return;
                }
            } catch (Exception ignored) {
                // cai para o cancelamento abaixo
            }
            handler.cancel();
            showError(I18n.t("O certificado do computador não confere com o que foi escaneado. ")
                    + I18n.t("Se você reinstalou o PhoneCóde, escaneie o QR Code de novo."));
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            // Só páginas do próprio PhoneCóde; qualquer outro endereço é ignorado.
            return !isSameOrigin(request.getUrl());
        }

        @Override
        public void onPageStarted(WebView view, String url, Bitmap favicon) {
            super.onPageStarted(view, url, favicon);
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request.isForMainFrame()) {
                showError(I18n.t("Não consegui falar com o computador (") + saved.host + ":" + saved.port + "). "
                        + I18n.t("Confira se o PhoneCóde está aberto no computador e se o celular está no mesmo Wi-Fi."));
            }
        }
    }

    /** Janelas de aviso/confirmação da página (por exemplo, "Encerrar definitivamente?") e câmera negada. */
    private final class DialogsClient extends WebChromeClient {
        @Override
        public boolean onJsAlert(WebView view, String url, String message, JsResult result) {
            new AlertDialog.Builder(MainActivity.this, AlertDialog.THEME_DEVICE_DEFAULT_DARK)
                    .setMessage(message)
                    .setPositiveButton("OK", (d, w) -> result.confirm())
                    .setOnCancelListener(d -> result.cancel())
                    .show();
            return true;
        }

        @Override
        public boolean onJsConfirm(WebView view, String url, String message, JsResult result) {
            new AlertDialog.Builder(MainActivity.this, AlertDialog.THEME_DEVICE_DEFAULT_DARK)
                    .setMessage(message)
                    .setPositiveButton("OK", (d, w) -> result.confirm())
                    .setNegativeButton(I18n.t("Cancelar"), (d, w) -> result.cancel())
                    .setOnCancelListener(d -> result.cancel())
                    .show();
            return true;
        }

        @Override
        public void onPermissionRequest(PermissionRequest request) {
            // A câmera é usada somente pela tela nativa de QR; a página não precisa dela aqui.
            request.deny();
        }
    }

    /** Ponte que a página usa para abrir o leitor de QR nativo (window.PhoneCodeApp.scan()). */
    private final class Bridge {
        @JavascriptInterface
        public void scan() {
            runOnUiThread(() -> openScanner());
        }

        @JavascriptInterface
        public boolean notificationsEnabled() {
            return Prefs.notificationsEnabled(MainActivity.this) && hasNotificationPermission();
        }

        @JavascriptInterface
        public void setNotifications(boolean enable) {
            runOnUiThread(() -> {
                if (!enable) {
                    Prefs.setNotificationsEnabled(MainActivity.this, false);
                    WatchService.stop(MainActivity.this);
                    tellPage("off");
                } else if (hasNotificationPermission()) {
                    enableNotifications();
                } else {
                    requestPermissions(new String[] {android.Manifest.permission.POST_NOTIFICATIONS}, REQUEST_NOTIFICATIONS);
                }
            });
        }

        @JavascriptInterface
        public boolean voiceAvailable() {
            return !getPackageManager().queryIntentActivities(
                    new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH), 0).isEmpty();
        }

        @JavascriptInterface
        public void listen() {
            runOnUiThread(() -> startVoiceInput());
        }

        @JavascriptInterface
        public void openBatterySettings() {
            runOnUiThread(() -> {
                try {
                    startActivity(new Intent(android.provider.Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
                } catch (Exception e) {
                    // Alguns aparelhos não têm essa tela; sem problema.
                }
            });
        }

        @JavascriptInterface
        public String version() {
            return versionName();
        }
    }
}

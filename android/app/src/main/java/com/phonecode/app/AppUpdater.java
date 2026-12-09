package com.phonecode.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Atualiza o próprio app a partir da página de Releases do GitHub.
 * O Android só aceita o arquivo se ele tiver a mesma assinatura do app instalado.
 */
final class AppUpdater {
    private static final String RELEASE_API =
            "https://api.github.com/repos/Freddynic/phonecode/releases/tags/android-latest";
    private static final long AUTO_CHECK_EVERY_MS = 6L * 60 * 60 * 1000;
    private static final long MAX_APK_BYTES = 150L * 1024 * 1024;
    private static volatile boolean busy;

    private AppUpdater() {
    }

    static final class Info {
        final long versionCode;
        final int build;
        final String url;
        final String sha256;

        Info(long versionCode, int build, String url, String sha256) {
            this.versionCode = versionCode;
            this.build = build;
            this.url = url;
            this.sha256 = sha256;
        }
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences("phonecode_app_update", Context.MODE_PRIVATE);
    }

    private static String apkName(Context context) {
        return context.getPackageName().endsWith(".little") ? "PhoneCodeLittle.apk" : "PhoneCode.apk";
    }

    static long currentVersionCode(Context context) {
        try {
            PackageInfo info = context.getPackageManager().getPackageInfo(context.getPackageName(), 0);
            return info.getLongVersionCode();
        } catch (PackageManager.NameNotFoundException e) {
            return 0;
        }
    }

    private static byte[] get(String address, long limit) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) new URL(address).openConnection();
        connection.setConnectTimeout(15000);
        connection.setReadTimeout(60000);
        connection.setRequestProperty("User-Agent", "PhoneCode-app");
        connection.setRequestProperty("Accept", address.startsWith("https://api.github.com")
                ? "application/vnd.github+json" : "application/octet-stream");
        try {
            int status = connection.getResponseCode();
            if (status != 200) throw new IOException(I18n.t("O GitHub respondeu ") + status + ".");
            try (InputStream in = connection.getInputStream()) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] buffer = new byte[64 * 1024];
                int read;
                while ((read = in.read(buffer)) > 0) {
                    out.write(buffer, 0, read);
                    if (out.size() > limit) throw new IOException(I18n.t("Arquivo grande demais."));
                }
                return out.toByteArray();
            }
        } finally {
            connection.disconnect();
        }
    }

    /** Dados do APK desta versão do app na página de Releases. */
    static Info fetch(Context context) throws Exception {
        JSONObject release = new JSONObject(new String(get(RELEASE_API, 2 * 1024 * 1024), "UTF-8"));
        Matcher matcher = Pattern.compile("compila[cç][aã]o\\s+(\\d+)").matcher(release.optString("name"));
        if (!matcher.find()) throw new IOException(I18n.t("Não achei o número da versão no GitHub."));
        int build = Integer.parseInt(matcher.group(1));
        JSONArray assets = release.optJSONArray("assets");
        String wanted = apkName(context);
        for (int i = 0; assets != null && i < assets.length(); i++) {
            JSONObject asset = assets.getJSONObject(i);
            if (!wanted.equals(asset.optString("name"))) continue;
            String url = asset.optString("browser_download_url");
            if (!url.startsWith("https://github.com/Freddynic/phonecode/releases/download/")) {
                throw new IOException(I18n.t("Endereço de download inesperado."));
            }
            String digest = asset.isNull("digest") ? "" : asset.optString("digest");
            String sha = digest.startsWith("sha256:") ? digest.substring(7).toLowerCase(Locale.ROOT) : null;
            // A compilação N do GitHub vira o versionCode N + 1000 (veja o workflow).
            return new Info(build + 1000L, build, url, sha);
        }
        throw new IOException(I18n.t("A página de Releases não tem o ") + wanted + ".");
    }

    /** Ao abrir o app: confere de vez em quando e, se houver versão nova, pergunta se quer atualizar. */
    static void autoCheck(Activity activity) {
        SharedPreferences prefs = prefs(activity);
        long now = System.currentTimeMillis();
        if (now - prefs.getLong("last_check", 0) < AUTO_CHECK_EVERY_MS) return;
        prefs.edit().putLong("last_check", now).apply();
        check(activity, false);
    }

    /** Procura atualização; [manual] = o usuário tocou no botão (então avisa também quando não há). */
    static void check(Activity activity, boolean manual) {
        if (busy) return;
        Context app = activity.getApplicationContext();
        if (manual) Toast.makeText(app, I18n.t("Procurando atualização do app…"), Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            try {
                Info info = fetch(app);
                boolean newer = info.versionCode > currentVersionCode(app);
                boolean skipped = !manual && prefs(app).getLong("skipped_code", 0) == info.versionCode;
                activity.runOnUiThread(() -> {
                    if (activity.isFinishing() || activity.isDestroyed()) return;
                    if (newer && !skipped) {
                        offer(activity, info);
                    } else if (manual) {
                        Toast.makeText(app, I18n.t("O app já está na versão mais nova."), Toast.LENGTH_SHORT).show();
                    }
                });
            } catch (Exception e) {
                if (manual) {
                    activity.runOnUiThread(() -> Toast.makeText(app,
                            I18n.t("Não consegui procurar atualização. Confira a internet do celular."), Toast.LENGTH_LONG).show());
                }
            }
        }, "phonecode-app-update-check").start();
    }

    private static void offer(Activity activity, Info info) {
        new AlertDialog.Builder(activity)
                .setTitle(I18n.t("Atualização do app"))
                .setMessage(I18n.t("Há uma versão nova do app (compilação ") + info.build + I18n.t("). Atualizar agora?\n\n")
                        + I18n.t("A conversa e o pareamento continuam."))
                .setPositiveButton(I18n.t("Atualizar"), (d, w) -> install(activity, info))
                .setNegativeButton(I18n.t("Depois"), (d, w) ->
                        prefs(activity).edit().putLong("skipped_code", info.versionCode).apply())
                .show();
    }

    private static void install(Activity activity, Info info) {
        PackageManager pm = activity.getPackageManager();
        if (!pm.canRequestPackageInstalls()) {
            new AlertDialog.Builder(activity)
                    .setTitle(I18n.t("Permitir atualizações"))
                    .setMessage(I18n.t("Para o app se atualizar sozinho, o Android pede uma permissão uma única vez: ")
                            + I18n.t("na próxima tela, ative \"Permitir desta fonte\" e volte aqui."))
                    .setPositiveButton(I18n.t("Abrir"), (d, w) -> {
                        try {
                            activity.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                    Uri.parse("package:" + activity.getPackageName())));
                        } catch (RuntimeException ignored) {
                            // Alguns aparelhos não têm essa tela.
                        }
                    })
                    .setNegativeButton(I18n.t("Cancelar"), null)
                    .show();
            return;
        }
        Context app = activity.getApplicationContext();
        busy = true;
        Toast.makeText(app, I18n.t("Baixando a atualização…"), Toast.LENGTH_LONG).show();
        new Thread(() -> {
            try {
                byte[] apk = get(info.url, MAX_APK_BYTES);
                if (info.sha256 != null && !info.sha256.equals(sha256(apk))) {
                    throw new IOException(I18n.t("O arquivo baixado veio corrompido. Tente de novo."));
                }
                File dir = new File(app.getCacheDir(), "update");
                if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException(I18n.t("Sem espaço para baixar."));
                File file = new File(dir, "app.apk");
                try (OutputStream out = new FileOutputStream(file)) {
                    out.write(apk);
                }
                commit(app, file);
            } catch (Exception e) {
                String text = e.getMessage() == null ? I18n.t("erro desconhecido") : e.getMessage();
                activity.runOnUiThread(() -> Toast.makeText(app, I18n.t("A atualização falhou: ") + text, Toast.LENGTH_LONG).show());
            } finally {
                busy = false;
            }
        }, "phonecode-app-update").start();
    }

    private static String sha256(byte[] data) throws Exception {
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(data);
        StringBuilder out = new StringBuilder();
        for (byte b : digest) out.append(String.format(Locale.ROOT, "%02x", b));
        return out.toString();
    }

    private static void commit(Context context, File apk) throws IOException {
        PackageInstaller installer = context.getPackageManager().getPackageInstaller();
        PackageInstaller.SessionParams params =
                new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        params.setAppPackageName(context.getPackageName());
        if (Build.VERSION.SDK_INT >= 31) {
            // A partir da segunda atualização feita pelo próprio app, o Android 12+ pode instalar sem perguntar.
            params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
        }
        int id = installer.createSession(params);
        PackageInstaller.Session session = installer.openSession(id);
        try {
            try (OutputStream out = session.openWrite("phonecode.apk", 0, apk.length());
                 InputStream in = new FileInputStream(apk)) {
                byte[] buffer = new byte[64 * 1024];
                int read;
                while ((read = in.read(buffer)) > 0) out.write(buffer, 0, read);
                session.fsync(out);
            }
            int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
            PendingIntent result = PendingIntent.getBroadcast(
                    context, id, new Intent(context, InstallResultReceiver.class), flags);
            session.commit(result.getIntentSender());
        } finally {
            session.close();
        }
    }
}

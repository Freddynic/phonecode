package com.phonecode.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.os.Build;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.FileOutputStream;
import java.io.PrintWriter;
import java.io.StringWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Date;

/**
 * Se o app fechar por causa de um erro, guarda o motivo e o mostra na próxima abertura,
 * para o usuário poder mandar uma foto/cópia. Nada é enviado pela internet.
 */
final class CrashLog {
    private static final String FILE = "ultimo-erro.txt";

    private CrashLog() {
    }

    static void install(Context context) {
        final File file = new File(context.getFilesDir(), FILE);
        final Thread.UncaughtExceptionHandler previous = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler((thread, error) -> {
            try {
                StringWriter trace = new StringWriter();
                error.printStackTrace(new PrintWriter(trace));
                String text = I18n.t("PhoneCóde ") + I18n.t("(app Android)\n") + new Date() + "\n"
                        + Build.MANUFACTURER + " " + Build.MODEL + I18n.t(" · Android ") + Build.VERSION.RELEASE
                        + " (API " + Build.VERSION.SDK_INT + ")\nThread: " + thread.getName() + "\n\n" + trace;
                if (text.length() > 6000) {
                    text = text.substring(0, 6000);
                }
                try (FileOutputStream out = new FileOutputStream(file)) {
                    out.write(text.getBytes(StandardCharsets.UTF_8));
                }
            } catch (Exception ignored) {
                // não atrapalha o fechamento normal
            }
            if (previous != null) {
                previous.uncaughtException(thread, error);
            }
        });
    }

    /** Mostra (uma vez) o erro da última vez que o app fechou, se houver. */
    static void showIfAny(Activity activity) {
        final File file = new File(activity.getFilesDir(), FILE);
        if (!file.isFile()) {
            return;
        }
        final String text;
        try {
            text = new String(Files.readAllBytes(file.toPath()), StandardCharsets.UTF_8);
        } catch (Exception e) {
            file.delete();
            return;
        }
        file.delete();

        TextView view = new TextView(activity);
        view.setText(I18n.t("O app fechou por um erro da última vez. Toque em “Copiar” e cole numa conversa, ")
                + I18n.t("ou tire uma foto desta tela e mande para quem está ajudando.\n\n") + text);
        view.setTextSize(12);
        view.setTextIsSelectable(true);
        int pad = Ui.dp(activity, 16);
        view.setPadding(pad, pad, pad, pad);
        ScrollView scroll = new ScrollView(activity);
        scroll.addView(view);
        new AlertDialog.Builder(activity, AlertDialog.THEME_DEVICE_DEFAULT_DARK)
                .setTitle(I18n.t("Relatório de erro"))
                .setView(scroll)
                .setPositiveButton(I18n.t("Copiar"), (d, w) -> {
                    ClipboardManager clipboard = (ClipboardManager) activity.getSystemService(Context.CLIPBOARD_SERVICE);
                    if (clipboard != null) {
                        clipboard.setPrimaryClip(ClipData.newPlainText(I18n.t("Erro do PhoneCóde"), text));
                        Toast.makeText(activity, "Copiado.", Toast.LENGTH_SHORT).show();
                    }
                })
                .setNegativeButton(I18n.t("Fechar"), null)
                .show();
    }
}

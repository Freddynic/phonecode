package com.phonecode.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.graphics.drawable.Icon;
import android.os.Build;
import android.os.IBinder;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.security.cert.X509Certificate;

/**
 * Mantém uma conexão com o computador (pedido longo a /api/events) e mostra uma notificação quando
 * o Codex termina, pede autorização ou dá erro. Só roda se o usuário ligar os avisos.
 */
public class WatchService extends Service {
    static final String ACTION_STOP = "com.phonecode.app.STOP_WATCH";
    private static final String CHANNEL_SERVICE = "servico";
    private static final String CHANNEL_ALERTS = "avisos";
    private static final int ONGOING_ID = 1;

    private volatile boolean running = false;
    private Thread worker;
    /** 0 = conectando, 1 = conectado, 2 = sem conexão (o que a notificação fixa mostra agora). */
    private volatile int shownState = 0;

    static void start(Context context) {
        context.startForegroundService(new Intent(context, WatchService.class));
    }

    static void stop(Context context) {
        context.stopService(new Intent(context, WatchService.class));
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            Prefs.setNotificationsEnabled(this, false);
            running = false;
            stopForeground(STOP_FOREGROUND_REMOVE);
            stopSelf();
            return START_NOT_STICKY;
        }
        createChannels();
        // Todo startForegroundService() precisa ser seguido de startForeground() logo em seguida.
        enterForeground(ongoingText(shownState));
        if (worker == null || !worker.isAlive()) {
            running = true;
            worker = new Thread(this::loop, "phonecode-avisos");
            worker.start();
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        if (worker != null) {
            worker.interrupt();
        }
        super.onDestroy();
    }

    private void loop() {
        long after = -1;
        long backoff = 3000;
        while (running) {
            Prefs.Saved saved = Prefs.load(this);
            if (saved == null) {
                sleepQuietly(10000);
                continue;
            }
            try {
                X509Certificate ca = PinnedCerts.parse(saved.caDer);
                String cookie = Flavor.cookie(this, saved.origin());
                PinnedHttp.Response response = PinnedHttp.get(saved.host, saved.port, ca,
                        "/api/events?after=" + after + "&wait=25", cookie, 8000, 40000);
                if (response.status == 401) {
                    onSessionExpired();
                    return;
                }
                if (response.status != 200) {
                    throw new IOException("HTTP " + response.status);
                }
                JSONObject body = new JSONObject(response.body);
                long seq = body.getLong("seq");
                JSONArray events = body.getJSONArray("events");
                boolean firstRound = after < 0;
                after = seq;
                setConnected(true);
                backoff = 3000;
                if (!firstRound && !Flavor.chatVisible()) {
                    for (int i = 0; i < events.length(); i++) {
                        JSONObject event = events.getJSONObject(i);
                        showAlert(event.getLong("seq"), event.optString("kind"),
                                event.optString("title", "PhoneCóde"), event.optString("text"));
                    }
                }
            } catch (IOException | JSONException | java.security.cert.CertificateException e) {
                if (!running) {
                    return;
                }
                setConnected(false);
                sleepQuietly(backoff);
                backoff = Math.min(backoff * 2, 60000);
            } catch (RuntimeException e) {
                if (!running) {
                    return;
                }
                setConnected(false);
                sleepQuietly(backoff);
                backoff = Math.min(backoff * 2, 60000);
            }
        }
    }

    private void sleepQuietly(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    private void onSessionExpired() {
        Prefs.setNotificationsEnabled(this, false);
        running = false;
        stopForeground(STOP_FOREGROUND_REMOVE);
        showAlert(2, "session", I18n.t("Avisos pausados"),
                I18n.t("A conexão com o computador expirou. Abra o PhoneCóde e conecte de novo."));
        stopSelf();
    }

    private void setConnected(boolean connected) {
        int target = connected ? 1 : 2;
        if (shownState == target) {
            return;
        }
        shownState = target;
        getSystemService(NotificationManager.class).notify(ONGOING_ID, buildOngoing(ongoingText(target)));
    }

    private static String ongoingText(int state) {
        return state == 1 ? I18n.t("Conectado ao computador")
                : state == 2 ? I18n.t("Sem conexão com o computador") : I18n.t("Conectando ao computador…");
    }

    private void createChannels() {
        NotificationManager manager = getSystemService(NotificationManager.class);
        NotificationChannel service = new NotificationChannel(
                CHANNEL_SERVICE, I18n.t("Conexão com o computador"), NotificationManager.IMPORTANCE_LOW);
        service.setDescription(I18n.t("Mostra se o celular está conectado ao computador."));
        NotificationChannel alerts = new NotificationChannel(
                CHANNEL_ALERTS, I18n.t("Avisos do Codex"), NotificationManager.IMPORTANCE_HIGH);
        alerts.setDescription(I18n.t("Quando o Codex termina uma tarefa, pede autorização ou dá erro."));
        manager.createNotificationChannel(service);
        manager.createNotificationChannel(alerts);
    }

    private PendingIntent openAppIntent() {
        Intent open = new Intent(this, Flavor.chatActivity());
        open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        return PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    private Notification buildOngoing(String text) {
        Intent stop = new Intent(this, WatchService.class).setAction(ACTION_STOP);
        PendingIntent stopIntent = PendingIntent.getService(this, 1, stop, PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, CHANNEL_SERVICE)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("PhoneCóde")
                .setContentText(text)
                .setOngoing(true)
                .setShowWhen(false)
                .setContentIntent(openAppIntent())
                .addAction(new Notification.Action.Builder(
                        Icon.createWithResource(this, R.drawable.ic_stat), I18n.t("Parar avisos"), stopIntent).build())
                .build();
    }

    private void enterForeground(String text) {
        Notification notification = buildOngoing(text);
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(ONGOING_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(ONGOING_ID, notification);
        }
    }

    private void showAlert(long id, String kind, String title, String text) {
        Notification publicVersion = new Notification.Builder(this, CHANNEL_ALERTS)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("PhoneCóde")
                .setContentText(I18n.t("Há um aviso do Codex."))
                .build();
        Notification notification = new Notification.Builder(this, CHANNEL_ALERTS)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(title)
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text))
                .setAutoCancel(true)
                .setVisibility(Notification.VISIBILITY_PRIVATE)
                .setPublicVersion(publicVersion)
                .setContentIntent(openAppIntent())
                .build();
        NotificationManager manager = getSystemService(NotificationManager.class);
        // Um aviso de aprovação precisa chamar atenção; os demais reaproveitam o mesmo espaço por tipo.
        int notificationId = "approval".equals(kind) ? (int) (1000 + id % 1000) : "done".equals(kind) ? 2 : "error".equals(kind) ? 3 : 4;
        manager.notify(notificationId, notification);
    }
}

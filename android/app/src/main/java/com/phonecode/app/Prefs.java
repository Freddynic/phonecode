package com.phonecode.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Base64;

/** Guarda, no armazenamento privado do app, qual computador foi pareado e a CA dele. */
public final class Prefs {
    private static final String FILE = "phonecode_pairing";

    public static final class Saved {
        final String host;
        final int port;
        final byte[] caDer;
        final String fingerprint;

        Saved(String host, int port, byte[] caDer, String fingerprint) {
            this.host = host;
            this.port = port;
            this.caDer = caDer;
            this.fingerprint = fingerprint;
        }

        String origin() {
            return "https://" + host + ":" + port;
        }
    }

    private Prefs() {
    }

    static Saved load(Context context) {
        SharedPreferences prefs = context.getSharedPreferences(FILE, Context.MODE_PRIVATE);
        String host = prefs.getString("host", null);
        String ca = prefs.getString("ca", null);
        String fp = prefs.getString("fp", null);
        int port = prefs.getInt("port", 0);
        if (host == null || ca == null || fp == null || port <= 0) {
            return null;
        }
        try {
            return new Saved(host, port, Base64.decode(ca, Base64.NO_WRAP), fp);
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    static void save(Context context, String host, int port, byte[] caDer, String fingerprint) {
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit()
                .putString("host", host)
                .putInt("port", port)
                .putString("ca", Base64.encodeToString(caDer, Base64.NO_WRAP))
                .putString("fp", fingerprint)
                .apply();
    }

    static boolean notificationsEnabled(Context context) {
        return context.getSharedPreferences("phonecode_settings", Context.MODE_PRIVATE)
                .getBoolean("notifications", false);
    }

    static void setNotificationsEnabled(Context context, boolean enabled) {
        context.getSharedPreferences("phonecode_settings", Context.MODE_PRIVATE).edit()
                .putBoolean("notifications", enabled).apply();
    }

    static void clear(Context context) {
        context.getSharedPreferences(FILE, Context.MODE_PRIVATE).edit().clear().apply();
    }
}

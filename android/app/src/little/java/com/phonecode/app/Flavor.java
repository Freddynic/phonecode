package com.phonecode.app;

import android.content.Context;
import android.webkit.CookieManager;

/** O que muda entre as versões. Esta é a PhoneCodeLittle (chat em modo web). */
final class Flavor {
    private Flavor() {
    }

    static Class<?> chatActivity() {
        return MainActivity.class;
    }

    static boolean chatVisible() {
        return MainActivity.isVisible();
    }

    static String cookie(Context context, String origin) {
        return CookieManager.getInstance().getCookie(origin);
    }

    static void onNewPairing(Context context) {
        // O WebView guarda os cookies sozinho.
    }
}

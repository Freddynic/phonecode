package com.phonecode.app;

import android.content.Context;

/** O que muda entre as versões. Esta é a PhoneCode (visual nativo). */
final class Flavor {
    private Flavor() {
    }

    static Class<?> chatActivity() {
        return NativeActivity.class;
    }

    static boolean chatVisible() {
        return NativeActivity.isVisible();
    }

    static String cookie(Context context, String origin) {
        return NativeSession.INSTANCE.cookieHeader(context, origin);
    }

    static void onNewPairing(Context context) {
        // Pareamento novo: os cookies antigos não valem mais.
        NativeSession.INSTANCE.clear(context);
    }
}

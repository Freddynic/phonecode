package com.phonecode.app;

import android.app.Application;

public class PhoneCodeApp extends Application {
    @Override
    public void onCreate() {
        super.onCreate();
        CrashLog.install(this);
    }
}

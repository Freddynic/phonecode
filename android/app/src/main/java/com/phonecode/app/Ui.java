package com.phonecode.app;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Pequenos ajudantes para montar as telas do app (tema escuro, botões grandes). */
final class Ui {
    static final int BG = Color.parseColor("#10131B");
    static final int TEXT = Color.parseColor("#EDF0F7");
    static final int MUTED = Color.parseColor("#AAB5CA");
    static final int PRIMARY = Color.parseColor("#4568E8");
    static final int SECONDARY = Color.parseColor("#252E42");
    static final int ERROR = Color.parseColor("#FF9A9A");

    private Ui() {
    }

    static int dp(Context context, int value) {
        return Math.round(TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_DIP, value, context.getResources().getDisplayMetrics()));
    }

    static TextView title(Context context, String text) {
        TextView view = new TextView(context);
        view.setText(text);
        view.setTextColor(TEXT);
        view.setTextSize(TypedValue.COMPLEX_UNIT_SP, 24);
        view.setTypeface(Typeface.DEFAULT_BOLD);
        view.setPadding(0, 0, 0, dp(context, 10));
        return view;
    }

    static TextView body(Context context, String text) {
        TextView view = new TextView(context);
        view.setText(text);
        view.setTextColor(MUTED);
        view.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        view.setLineSpacing(0, 1.15f);
        view.setPadding(0, 0, 0, dp(context, 14));
        return view;
    }

    static Button button(Context context, String text, boolean primary, View.OnClickListener listener) {
        Button button = new Button(context);
        button.setText(text);
        button.setAllCaps(false);
        button.setTextColor(Color.WHITE);
        button.setTextSize(TypedValue.COMPLEX_UNIT_SP, 17);
        button.setTypeface(Typeface.DEFAULT_BOLD);
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(primary ? PRIMARY : SECONDARY);
        shape.setCornerRadius(dp(context, 14));
        button.setBackground(shape);
        button.setMinHeight(dp(context, 56));
        button.setOnClickListener(listener);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(context, 12);
        button.setLayoutParams(params);
        return button;
    }

    static LinearLayout column(Context context) {
        LinearLayout layout = new LinearLayout(context);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setGravity(Gravity.CENTER_VERTICAL);
        int pad = dp(context, 24);
        layout.setPadding(pad, pad, pad, pad);
        layout.setBackgroundColor(BG);
        return layout;
    }
}

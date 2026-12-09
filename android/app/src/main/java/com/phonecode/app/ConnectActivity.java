package com.phonecode.app;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.ResultPoint;
import com.journeyapps.barcodescanner.BarcodeCallback;
import com.journeyapps.barcodescanner.BarcodeResult;
import com.journeyapps.barcodescanner.DecoratedBarcodeView;
import com.journeyapps.barcodescanner.DefaultDecoderFactory;

import java.io.IOException;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Tela de conexão: escaneia o QR do computador (leitor embutido nesta mesma tela),
 * confere o certificado e guarda o pareamento.
 */
public class ConnectActivity extends Activity {
    static final String EXTRA_PAIR_CODE = "pairCode";
    static final String EXTRA_AUTO_SCAN = "autoScan";
    private static final int REQUEST_CAMERA = 41;

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());

    private TextView status;
    private Button scanButton;
    private Button pasteToggle;
    private EditText linkInput;
    private Button linkConnect;
    private LinearLayout scanPanel;
    private DecoratedBarcodeView scanner;
    private boolean busy = false;
    private boolean scanning = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        LinearLayout column = Ui.column(this);
        column.addView(Ui.title(this, I18n.t("Conectar ao computador")));
        column.addView(Ui.body(this,
                I18n.t("1. No computador, abra o PhoneCóde.\n")
                        + I18n.t("2. Toque no botão abaixo e aponte a câmera para o QR Code que aparece na tela do computador.\n\n")
                        + I18n.t("O celular e o computador precisam estar no mesmo Wi-Fi.")));

        scanButton = Ui.button(this, I18n.t("Escanear QR do computador"), true, v -> startScan());
        column.addView(scanButton);

        scanPanel = new LinearLayout(this);
        scanPanel.setOrientation(LinearLayout.VERTICAL);
        scanPanel.setVisibility(View.GONE);
        scanner = new DecoratedBarcodeView(this);
        scanner.setStatusText(I18n.t("Aponte para o QR Code do computador"));
        scanner.getBarcodeView().setDecoderFactory(
                new DefaultDecoderFactory(Collections.singletonList(BarcodeFormat.QR_CODE)));
        LinearLayout.LayoutParams scannerParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, Ui.dp(this, 380));
        scannerParams.topMargin = Ui.dp(this, 12);
        scanPanel.addView(scanner, scannerParams);
        scanPanel.addView(Ui.button(this, I18n.t("Cancelar"), false, v -> stopScan()));
        column.addView(scanPanel);

        status = Ui.body(this, "");
        status.setPadding(0, Ui.dp(this, 16), 0, 0);
        column.addView(status);

        pasteToggle = Ui.button(this, I18n.t("Colar o link de conexão"), false, v -> togglePaste());
        column.addView(pasteToggle);

        linkInput = new EditText(this);
        linkInput.setHint("https://192.168.…/pair#…");
        linkInput.setHintTextColor(Ui.MUTED);
        linkInput.setTextColor(Ui.TEXT);
        linkInput.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        linkInput.setVisibility(View.GONE);
        column.addView(linkInput);

        linkConnect = Ui.button(this, I18n.t("Conectar com este link"), true, v -> handleLink(linkInput.getText().toString()));
        linkConnect.setVisibility(View.GONE);
        column.addView(linkConnect);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(Ui.BG);
        scroll.addView(column);
        setContentView(scroll);

        CrashLog.showIfAny(this);

        if (savedInstanceState == null && getIntent().getBooleanExtra(EXTRA_AUTO_SCAN, false)) {
            startScan();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (scanning) {
            scanner.resume();
        }
    }

    @Override
    protected void onPause() {
        scanner.pause();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        executor.shutdownNow();
        super.onDestroy();
    }

    private void startScan() {
        if (busy || scanning) {
            return;
        }
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] {Manifest.permission.CAMERA}, REQUEST_CAMERA);
            return;
        }
        beginScanning();
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != REQUEST_CAMERA) {
            return;
        }
        if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
            beginScanning();
        } else {
            showMessage(I18n.t("Sem a permissão da câmera não dá para escanear. Permita a câmera nas configurações do app ")
                    + I18n.t("(Informações do app → Permissões) ou use “Colar o link de conexão”."), true);
        }
    }

    private void beginScanning() {
        scanning = true;
        scanPanel.setVisibility(View.VISIBLE);
        scanButton.setVisibility(View.GONE);
        showMessage("", false);
        scanner.decodeSingle(new BarcodeCallback() {
            @Override
            public void barcodeResult(BarcodeResult result) {
                if (result == null || result.getText() == null) {
                    return;
                }
                stopScan();
                handleLink(result.getText());
            }

            @Override
            public void possibleResultPoints(List<ResultPoint> resultPoints) {
                // não usamos
            }
        });
        scanner.resume();
    }

    private void stopScan() {
        scanning = false;
        scanner.pause();
        scanPanel.setVisibility(View.GONE);
        scanButton.setVisibility(View.VISIBLE);
    }

    private void togglePaste() {
        boolean show = linkInput.getVisibility() != View.VISIBLE;
        linkInput.setVisibility(show ? View.VISIBLE : View.GONE);
        linkConnect.setVisibility(show ? View.VISIBLE : View.GONE);
    }

    private void handleLink(String raw) {
        final PairingLink link;
        try {
            link = PairingLink.parse(raw);
        } catch (InvalidLinkException e) {
            showMessage(e.getMessage(), true);
            return;
        }
        setBusy(true);
        showMessage(I18n.t("Conectando ao computador…"), false);
        executor.execute(() -> {
            try {
                X509Certificate ca = PinnedCerts.fetchAndVerifyCa(link.host, link.port, link.fingerprint, 8000);
                byte[] der = ca.getEncoded();
                main.post(() -> {
                    Prefs.save(this, link.host, link.port, der, link.fingerprint);
                    Flavor.onNewPairing(this);
                    openChat(link.code);
                });
            } catch (CertificateException e) {
                main.post(() -> {
                    setBusy(false);
                    showMessage(I18n.t("O certificado do computador não confere com o QR. Isso acontece se o PhoneCóde foi ")
                            + I18n.t("reinstalado ou se o QR é de outro computador. Escaneie o QR que está na tela agora."), true);
                });
            } catch (IOException e) {
                main.post(() -> {
                    setBusy(false);
                    showMessage(I18n.t("Não consegui falar com o computador (") + link.host + ":" + link.port + "). "
                            + I18n.t("Confira se o PhoneCóde está aberto no computador e se o celular está no mesmo Wi-Fi."), true);
                });
            } catch (RuntimeException e) {
                main.post(() -> {
                    setBusy(false);
                    showMessage(I18n.t("Algo inesperado aconteceu. Tente escanear o QR de novo."), true);
                });
            }
        });
    }

    private void openChat(String code) {
        Intent intent = new Intent(this, Flavor.chatActivity());
        intent.putExtra(EXTRA_PAIR_CODE, code);
        startActivity(intent);
        finish();
    }

    private void setBusy(boolean value) {
        busy = value;
        scanButton.setEnabled(!value);
        linkConnect.setEnabled(!value);
    }

    private void showMessage(String text, boolean error) {
        status.setText(text);
        status.setTextColor(error ? Ui.ERROR : Color.parseColor("#9BE3B0"));
    }
}

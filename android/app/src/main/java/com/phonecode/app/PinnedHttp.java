package com.phonecode.app;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/**
 * Pedido HTTPS simples ao computador pareado, confiando somente na CA fixada
 * (a mesma regra do WebView). Usado pelo serviço de avisos.
 *
 * Esta classe não usa nada do Android para poder ser testada no computador.
 */
public final class PinnedHttp {
    private static final int MAX_BODY_BYTES = 256 * 1024;

    public static final class Response {
        public final int status;
        public final String body;

        Response(int status, String body) {
            this.status = status;
            this.body = body;
        }
    }

    private PinnedHttp() {
    }

    public static Response get(String host, int port, X509Certificate ca, String path, String cookie,
                               int connectTimeoutMs, int readTimeoutMs) throws IOException {
        X509TrustManager manager = new X509TrustManager() {
            @Override
            public void checkClientTrusted(X509Certificate[] chain, String authType) throws CertificateException {
                throw new CertificateException(I18n.t("Não aceitamos certificados de cliente."));
            }

            @Override
            public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException {
                if (chain == null || chain.length == 0) {
                    throw new CertificateException(I18n.t("O computador não enviou certificado."));
                }
                PinnedCerts.checkLeaf(chain[0], ca, host);
            }

            @Override
            public X509Certificate[] getAcceptedIssuers() {
                return new X509Certificate[0];
            }
        };
        HttpsURLConnection connection = null;
        try {
            SSLContext context = SSLContext.getInstance("TLS");
            context.init(null, new TrustManager[] {manager}, null);
            connection = (HttpsURLConnection) new URL("https://" + host + ":" + port + path).openConnection();
            connection.setSSLSocketFactory(context.getSocketFactory());
            // O endereço (IP) já é conferido no certificado por PinnedCerts.checkLeaf.
            connection.setHostnameVerifier((name, session) -> host.equals(name));
            connection.setConnectTimeout(connectTimeoutMs);
            connection.setReadTimeout(readTimeoutMs);
            connection.setInstanceFollowRedirects(false);
            connection.setRequestProperty("Accept", "application/json");
            if (cookie != null && !cookie.isEmpty()) {
                connection.setRequestProperty("Cookie", cookie);
            }
            int status = connection.getResponseCode();
            InputStream stream = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
            return new Response(status, stream == null ? "" : readLimited(stream));
        } catch (GeneralSecurityException e) {
            throw new IOException(I18n.t("Não foi possível iniciar a conexão segura."), e);
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    private static String readLimited(InputStream stream) throws IOException {
        try (InputStream in = stream) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[4096];
            int read;
            while ((read = in.read(buffer)) != -1) {
                if (out.size() + read > MAX_BODY_BYTES) {
                    throw new IOException(I18n.t("Resposta grande demais."));
                }
                out.write(buffer, 0, read);
            }
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        }
    }
}

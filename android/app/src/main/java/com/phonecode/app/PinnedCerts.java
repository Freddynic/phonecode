package com.phonecode.app;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.Collection;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicReference;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/**
 * Confiança "fixada" no certificado do computador do usuário.
 *
 * O QR traz a impressão digital (SHA-256) da autoridade certificadora (CA) criada pelo
 * PhoneCóde no computador. O app só confia em servidores cujo certificado foi assinado por
 * essa CA e cujo endereço IP confere. Nenhum outro certificado é aceito, nem o das
 * autoridades públicas do Android.
 *
 * Esta classe não usa nada do Android para poder ser testada no computador.
 */
public final class PinnedCerts {
    private PinnedCerts() {
    }

    public static String sha256Hex(byte[] data) throws CertificateException {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(data);
            StringBuilder out = new StringBuilder(64);
            for (byte b : digest) {
                out.append(String.format(Locale.ROOT, "%02x", b & 0xff));
            }
            return out.toString();
        } catch (GeneralSecurityException e) {
            throw new CertificateException(I18n.t("SHA-256 indisponível."), e);
        }
    }

    public static X509Certificate parse(byte[] der) throws CertificateException {
        return (X509Certificate) CertificateFactory.getInstance("X.509")
                .generateCertificate(new ByteArrayInputStream(der));
    }

    /** A CA precisa ter exatamente a impressão digital do QR, ser CA, autoassinada e estar no prazo. */
    public static void checkCa(X509Certificate ca, String expectedFingerprint) throws CertificateException {
        if (!sha256Hex(ca.getEncoded()).equals(expectedFingerprint.toLowerCase(Locale.ROOT))) {
            throw new CertificateException(I18n.t("O certificado do computador não confere com o QR."));
        }
        if (ca.getBasicConstraints() < 0) {
            throw new CertificateException(I18n.t("O certificado do QR não é de uma autoridade certificadora."));
        }
        try {
            ca.verify(ca.getPublicKey());
        } catch (GeneralSecurityException e) {
            throw new CertificateException(I18n.t("A autoridade certificadora não é válida."), e);
        }
        ca.checkValidity();
    }

    /** O certificado do servidor precisa ser assinado pela CA fixada, estar no prazo e valer para o IP. */
    public static void checkLeaf(X509Certificate leaf, X509Certificate ca, String host) throws CertificateException {
        if (!leaf.getIssuerX500Principal().equals(ca.getSubjectX500Principal())) {
            throw new CertificateException(I18n.t("O certificado do servidor não foi emitido pela CA do QR."));
        }
        try {
            leaf.verify(ca.getPublicKey());
        } catch (GeneralSecurityException e) {
            throw new CertificateException(I18n.t("A assinatura do certificado do servidor não confere."), e);
        }
        leaf.checkValidity();
        // O certificado do servidor não pode ser, ele mesmo, uma CA.
        if (leaf.getBasicConstraints() >= 0) {
            throw new CertificateException(I18n.t("Certificado do servidor inesperado."));
        }
        Collection<List<?>> names = leaf.getSubjectAlternativeNames();
        if (names != null) {
            for (List<?> entry : names) {
                // Tipo 7 = endereço IP.
                if (entry.size() >= 2 && Integer.valueOf(7).equals(entry.get(0)) && host.equals(entry.get(1))) {
                    return;
                }
            }
        }
        throw new CertificateException(I18n.t("O certificado do servidor não vale para o endereço ") + host + ".");
    }

    /**
     * Usado na primeira conexão: o servidor envia o certificado dele e o da CA. Procuramos a CA com a
     * impressão digital do QR, conferimos tudo e devolvemos a CA para guardar no app.
     */
    public static X509Certificate verifyServerChain(X509Certificate[] chain, String host, String fingerprint)
            throws CertificateException {
        if (chain == null || chain.length == 0) {
            throw new CertificateException(I18n.t("O computador não enviou certificado."));
        }
        for (int i = 1; i < chain.length; i++) {
            if (sha256Hex(chain[i].getEncoded()).equals(fingerprint.toLowerCase(Locale.ROOT))) {
                checkCa(chain[i], fingerprint);
                checkLeaf(chain[0], chain[i], host);
                return chain[i];
            }
        }
        throw new CertificateException(I18n.t("O certificado do computador não confere com o QR."));
    }

    /** Conecta ao computador, confere o certificado e devolve a CA confiável. */
    public static X509Certificate fetchAndVerifyCa(String host, int port, String fingerprint, int timeoutMs)
            throws IOException, CertificateException {
        final AtomicReference<X509Certificate> found = new AtomicReference<>();
        final AtomicReference<CertificateException> failure = new AtomicReference<>();
        X509TrustManager manager = new X509TrustManager() {
            @Override
            public void checkClientTrusted(X509Certificate[] chain, String authType) throws CertificateException {
                throw new CertificateException(I18n.t("Não aceitamos certificados de cliente."));
            }

            @Override
            public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException {
                try {
                    found.set(verifyServerChain(chain, host, fingerprint));
                } catch (CertificateException e) {
                    failure.set(e);
                    throw e;
                }
            }

            @Override
            public X509Certificate[] getAcceptedIssuers() {
                return new X509Certificate[0];
            }
        };
        try {
            SSLContext context = SSLContext.getInstance("TLS");
            context.init(null, new TrustManager[] {manager}, null);
            try (SSLSocket socket = (SSLSocket) context.getSocketFactory().createSocket()) {
                socket.connect(new InetSocketAddress(host, port), timeoutMs);
                socket.setSoTimeout(timeoutMs);
                socket.startHandshake();
            }
        } catch (GeneralSecurityException e) {
            throw new IOException(I18n.t("Não foi possível iniciar a conexão segura."), e);
        } catch (IOException e) {
            if (failure.get() != null) {
                throw failure.get();
            }
            throw e;
        }
        if (found.get() == null) {
            throw new CertificateException(I18n.t("O computador não apresentou um certificado válido."));
        }
        return found.get();
    }
}

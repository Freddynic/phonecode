package com.phonecode.app;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.regex.Pattern;

/**
 * Link de pareamento mostrado pelo PhoneCóde no computador (também é o conteúdo do QR):
 * {@code https://IP:PORTA/pair#CODIGO&fp=IMPRESSAO_DIGITAL_SHA256}.
 *
 * Esta classe não usa nada do Android para poder ser testada no computador.
 */
public final class PairingLink {
    private static final Pattern CODE = Pattern.compile("[A-Za-z0-9_-]{16,200}");
    private static final Pattern FINGERPRINT = Pattern.compile("[0-9a-f]{64}");

    public final String host;
    public final int port;
    public final String code;
    /** SHA-256 (hex minúsculo) do certificado da autoridade local do computador. */
    public final String fingerprint;

    private PairingLink(String host, int port, String code, String fingerprint) {
        this.host = host;
        this.port = port;
        this.code = code;
        this.fingerprint = fingerprint;
    }

    public static PairingLink parse(String raw) throws InvalidLinkException {
        if (raw == null || raw.trim().isEmpty() || raw.length() > 600) {
            throw new InvalidLinkException(I18n.t("Esse QR não é do PhoneCóde."));
        }
        URI uri;
        try {
            uri = new URI(raw.trim());
        } catch (URISyntaxException e) {
            throw new InvalidLinkException(I18n.t("Esse QR não é do PhoneCóde."));
        }
        String path = uri.getPath() == null ? "" : uri.getPath();
        if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost() == null
                || !(path.equals("/pair") || path.equals("/paring")) || uri.getFragment() == null) {
            throw new InvalidLinkException(I18n.t("Esse QR não é do PhoneCóde. Aponte a câmera para o QR que aparece na tela do computador."));
        }
        String host = uri.getHost();
        if (!isPrivateIpv4(host)) {
            throw new InvalidLinkException(I18n.t("O endereço do QR não é de uma rede local (casa ou escritório). Por segurança, o app só conecta a computadores da sua rede."));
        }
        int port = uri.getPort();
        if (port < 1 || port > 65535) {
            throw new InvalidLinkException(I18n.t("Esse QR não é do PhoneCóde."));
        }
        String code = null;
        String fingerprint = null;
        for (String part : uri.getFragment().split("&")) {
            if (code == null) {
                code = part;
            } else if (part.startsWith("fp=")) {
                fingerprint = part.substring(3).toLowerCase(java.util.Locale.ROOT);
            }
        }
        if (code == null || !CODE.matcher(code).matches()) {
            throw new InvalidLinkException(I18n.t("Esse QR não é do PhoneCóde."));
        }
        if (fingerprint == null || !FINGERPRINT.matcher(fingerprint).matches()) {
            throw new InvalidLinkException(I18n.t("Esse QR é de uma versão antiga do PhoneCóde. Atualize o PhoneCóde no computador para a versão 0.10.0 ou mais nova e escaneie o QR de novo."));
        }
        return new PairingLink(host, port, code, fingerprint);
    }

    /** Aceita somente endereços IPv4 de redes locais: 10/8, 172.16/12, 192.168/16 e 100.64/10. */
    static boolean isPrivateIpv4(String host) {
        String[] parts = host.split("\\.", -1);
        if (parts.length != 4) {
            return false;
        }
        int[] octets = new int[4];
        for (int i = 0; i < 4; i++) {
            if (parts[i].isEmpty() || parts[i].length() > 3) {
                return false;
            }
            for (int j = 0; j < parts[i].length(); j++) {
                if (!Character.isDigit(parts[i].charAt(j))) {
                    return false;
                }
            }
            octets[i] = Integer.parseInt(parts[i]);
            if (octets[i] > 255) {
                return false;
            }
        }
        return octets[0] == 10
                || (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31)
                || (octets[0] == 192 && octets[1] == 168)
                || (octets[0] == 100 && octets[1] >= 64 && octets[1] <= 127);
    }
}

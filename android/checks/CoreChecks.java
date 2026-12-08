import com.phonecode.app.InvalidLinkException;
import com.phonecode.app.PairingLink;
import com.phonecode.app.PinnedCerts;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Base64;

/** Verificações do núcleo do app (sem Android). Uso: CoreChecks HOST PORTA FP CA.pem LEAF.pem OUTRA_CA.pem PORTA_FECHADA */
public final class CoreChecks {
    static int failures = 0;

    static void check(boolean ok, String name) {
        System.out.println((ok ? "OK    " : "FALHOU ") + name);
        if (!ok) failures++;
    }

    static X509Certificate pem(String path) throws Exception {
        String text = new String(Files.readAllBytes(Paths.get(path)), "US-ASCII");
        String body = text.replaceAll("-----[A-Z ]+-----", "").replaceAll("\\s", "");
        return PinnedCerts.parse(Base64.getDecoder().decode(body));
    }

    static boolean rejects(String raw) {
        try {
            PairingLink.parse(raw);
            return false;
        } catch (InvalidLinkException e) {
            return e.getMessage() != null && !e.getMessage().isEmpty();
        }
    }

    public static void main(String[] args) throws Exception {
        String host = args[0];
        int port = Integer.parseInt(args[1]);
        String fp = args[2];
        X509Certificate ca = pem(args[3]);
        X509Certificate leaf = pem(args[4]);
        X509Certificate otherCa = pem(args[5]);
        int closedPort = Integer.parseInt(args[6]);

        // --- link do QR ---
        String code = "abcdefghijklmnopqrstuvwxyz012345";
        PairingLink link = PairingLink.parse("https://192.168.1.20:8765/pair#" + code + "&fp=" + fp.toUpperCase());
        check(link.host.equals("192.168.1.20") && link.port == 8765 && link.code.equals(code) && link.fingerprint.equals(fp), "QR válido é lido (fp em maiúsculas vira minúsculas)");
        check(PairingLink.parse("https://10.0.0.5:1/pair#" + code + "&fp=" + fp).host.equals("10.0.0.5"), "10.x aceito");
        check(PairingLink.parse("https://172.20.0.5:1/pair#" + code + "&fp=" + fp).host.equals("172.20.0.5"), "172.16-31 aceito");
        check(rejects("https://8.8.8.8:8765/pair#" + code + "&fp=" + fp), "IP público recusado");
        check(rejects("https://172.32.0.1:8765/pair#" + code + "&fp=" + fp), "172.32 recusado");
        check(rejects("https://192.168.1.20.evil.com:8765/pair#" + code + "&fp=" + fp), "nome de domínio recusado");
        check(rejects("http://192.168.1.20:8765/pair#" + code + "&fp=" + fp), "http recusado");
        check(rejects("https://192.168.1.20:8765/outra#" + code + "&fp=" + fp), "caminho diferente de /pair recusado");
        check(rejects("https://192.168.1.20/pair#" + code + "&fp=" + fp), "sem porta recusado");
        check(rejects("https://192.168.1.20:8765/pair#" + code), "QR sem impressão digital recusado (versão antiga)");
        check(rejects("https://192.168.1.20:8765/pair#curto&fp=" + fp), "código curto recusado");
        check(rejects("https://192.168.1.20:8765/pair#" + code + "&fp=zz"), "fp inválida recusada");
        check(rejects("https://192.168.1.20:8765/pair"), "sem fragmento recusado");
        check(rejects("") && rejects(null) && rejects("texto qualquer"), "lixo recusado");

        // --- certificados ---
        PinnedCerts.checkCa(ca, fp);
        check(true, "CA confere com a impressão digital");
        try { PinnedCerts.checkCa(otherCa, fp); check(false, "outra CA com a mesma fp"); }
        catch (CertificateException e) { check(true, "outra CA é recusada: " + e.getMessage()); }
        PinnedCerts.checkLeaf(leaf, ca, host);
        check(true, "certificado do servidor é aceito para o IP certo");
        try { PinnedCerts.checkLeaf(leaf, ca, "192.168.99.99"); check(false, "IP errado"); }
        catch (CertificateException e) { check(true, "IP errado recusado: " + e.getMessage()); }
        try { PinnedCerts.checkLeaf(leaf, otherCa, host); check(false, "CA errada"); }
        catch (CertificateException e) { check(true, "assinatura de outra CA recusada: " + e.getMessage()); }
        try { PinnedCerts.checkLeaf(ca, ca, host); check(false, "CA como servidor"); }
        catch (CertificateException e) { check(true, "CA apresentada como servidor recusada"); }

        // --- conexão real (handshake TLS com o PhoneCóde) ---
        X509Certificate got = PinnedCerts.fetchAndVerifyCa(host, port, fp, 5000);
        check(PinnedCerts.sha256Hex(got.getEncoded()).equals(fp), "primeira conexão devolve a CA do QR");
        String wrong = (fp.charAt(0) == 'a' ? "b" : "a") + fp.substring(1);
        try { PinnedCerts.fetchAndVerifyCa(host, port, wrong, 5000); check(false, "fp errada"); }
        catch (CertificateException e) { check(true, "fp errada recusada na conexão: " + e.getMessage()); }
        try { PinnedCerts.fetchAndVerifyCa("127.0.0.2", port, fp, 3000); check(false, "IP diferente do certificado"); }
        catch (CertificateException e) { check(true, "IP diferente do certificado recusado"); }
        catch (IOException e) { check(true, "IP diferente: sem servidor lá (" + e.getClass().getSimpleName() + ")"); }
        try { PinnedCerts.fetchAndVerifyCa(host, closedPort, fp, 2000); check(false, "porta fechada"); }
        catch (CertificateException e) { check(false, "porta fechada não deve ser erro de certificado"); }
        catch (IOException e) { check(true, "porta fechada é erro de rede, não de certificado"); }

        System.out.println(failures == 0 ? "TUDO CERTO" : failures + " FALHA(S)");
        System.exit(failures == 0 ? 0 : 1);
    }
}

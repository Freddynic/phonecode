import com.phonecode.app.PinnedCerts;
import com.phonecode.app.PinnedHttp;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.security.cert.X509Certificate;
import java.util.Base64;

/** Pedidos HTTPS ao PhoneCóde real. Uso: HttpChecks HOST PORTA CA.pem OUTRA_CA.pem COOKIE */
public final class HttpChecks {
    static int failures = 0;

    static void check(boolean ok, String name) {
        System.out.println((ok ? "OK    " : "FALHOU ") + name);
        if (!ok) failures++;
    }

    static X509Certificate pem(String path) throws Exception {
        String text = new String(Files.readAllBytes(Paths.get(path)), "US-ASCII");
        return PinnedCerts.parse(Base64.getDecoder().decode(text.replaceAll("-----[A-Z ]+-----", "").replaceAll("\\s", "")));
    }

    public static void main(String[] args) throws Exception {
        String host = args[0];
        int port = Integer.parseInt(args[1]);
        X509Certificate ca = pem(args[2]);
        X509Certificate otherCa = pem(args[3]);
        String cookie = args[4];

        PinnedHttp.Response page = PinnedHttp.get(host, port, ca, "/manifest.webmanifest", null, 5000, 5000);
        check(page.status == 200 && page.body.contains("standalone"), "página pública lida com a CA fixada");

        PinnedHttp.Response noSession = PinnedHttp.get(host, port, ca, "/api/events?after=-1", null, 5000, 5000);
        check(noSession.status == 401, "sem sessão: 401");

        PinnedHttp.Response events = PinnedHttp.get(host, port, ca, "/api/events?after=-1", cookie, 5000, 5000);
        check(events.status == 200 && events.body.contains("\"seq\"") && events.body.contains("\"events\""), "com a sessão: 200 e JSON de avisos");

        long started = System.currentTimeMillis();
        PinnedHttp.Response waited = PinnedHttp.get(host, port, ca, "/api/events?after=0&wait=1", cookie, 5000, 8000);
        long took = System.currentTimeMillis() - started;
        check(waited.status == 200 && took >= 800, "o pedido de aviso espera (long-poll) até 1 s quando não há novidades (" + took + " ms)");

        try {
            PinnedHttp.get(host, port, otherCa, "/manifest.webmanifest", null, 5000, 5000);
            check(false, "outra CA");
        } catch (IOException e) {
            check(true, "com outra CA a conexão é recusada: " + e.getClass().getSimpleName());
        }
        try {
            PinnedHttp.get("127.0.0.2", port, ca, "/manifest.webmanifest", null, 2000, 2000);
            check(false, "IP diferente do certificado");
        } catch (IOException e) {
            check(true, "IP diferente do certificado é recusado: " + e.getClass().getSimpleName());
        }
        System.out.println(failures == 0 ? "TUDO CERTO" : failures + " FALHA(S)");
        System.exit(failures == 0 ? 0 : 1);
    }
}

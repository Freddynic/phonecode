package com.phonecode.app;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.util.Collections;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Traduções do app. O texto em português é a chave; as traduções ficam em
 * src/main/resources/i18n/en.json e es.json. Sem tradução, mostra o português.
 */
public final class I18n {
    private static volatile Map<String, String> table;
    private static volatile String loadedFor;

    private I18n() {
    }

    /** "pt", "en" ou "es", conforme o idioma do celular (português é o padrão). */
    public static String language() {
        String lang = Locale.getDefault().getLanguage();
        return "en".equals(lang) || "es".equals(lang) ? lang : "pt";
    }

    private static Map<String, String> table() {
        String lang = language();
        Map<String, String> current = table;
        if (current != null && lang.equals(loadedFor)) return current;
        Map<String, String> loaded = new HashMap<>();
        if (!"pt".equals(lang)) {
            try (InputStream in = I18n.class.getResourceAsStream("/i18n/" + lang + ".json")) {
                if (in != null) {
                    ByteArrayOutputStream out = new ByteArrayOutputStream();
                    byte[] buffer = new byte[16 * 1024];
                    int read;
                    while ((read = in.read(buffer)) > 0) out.write(buffer, 0, read);
                    parse(out.toString("UTF-8"), loaded);
                }
            } catch (Exception ignored) {
                // Sem tradução: fica em português.
            }
        }
        table = Collections.unmodifiableMap(loaded);
        loadedFor = lang;
        return table;
    }

    /** Lê um objeto JSON simples {"texto": "tradução", ...} (sem bibliotecas, para rodar também fora do Android). */
    static void parse(String json, Map<String, String> into) {
        int[] pos = {0};
        skip(json, pos);
        expect(json, pos, '{');
        skip(json, pos);
        if (peek(json, pos) == '}') return;
        while (true) {
            skip(json, pos);
            String key = string(json, pos);
            skip(json, pos);
            expect(json, pos, ':');
            skip(json, pos);
            String value = string(json, pos);
            if (!value.isEmpty()) into.put(key, value);
            skip(json, pos);
            char next = json.charAt(pos[0]++);
            if (next == '}') return;
            if (next != ',') throw new IllegalArgumentException("JSON inválido");
        }
    }

    private static char peek(String s, int[] pos) {
        return s.charAt(pos[0]);
    }

    private static void skip(String s, int[] pos) {
        while (pos[0] < s.length() && Character.isWhitespace(s.charAt(pos[0]))) pos[0]++;
    }

    private static void expect(String s, int[] pos, char c) {
        if (s.charAt(pos[0]++) != c) throw new IllegalArgumentException("JSON inválido");
    }

    private static String string(String s, int[] pos) {
        expect(s, pos, '"');
        StringBuilder out = new StringBuilder();
        while (true) {
            char c = s.charAt(pos[0]++);
            if (c == '"') return out.toString();
            if (c != '\\') {
                out.append(c);
                continue;
            }
            char e = s.charAt(pos[0]++);
            switch (e) {
                case 'n': out.append('\n'); break;
                case 't': out.append('\t'); break;
                case 'r': out.append('\r'); break;
                case 'b': out.append('\b'); break;
                case 'f': out.append('\f'); break;
                case 'u':
                    out.append((char) Integer.parseInt(s.substring(pos[0], pos[0] + 4), 16));
                    pos[0] += 4;
                    break;
                default: out.append(e);
            }
        }
    }

    /** Traduz uma frase. */
    public static String t(String pt) {
        String value = table().get(pt);
        return value != null ? value : pt;
    }

    private static volatile java.util.List<Object[]> patterns;
    private static volatile String patternsFor;

    /**
     * Traduz uma mensagem que veio do computador: primeiro a frase exata, depois frases com partes variáveis
     * (chaves com {0}, {1}…). Sem tradução, devolve a mensagem como veio.
     */
    public static String server(String message) {
        if (message == null || message.isEmpty()) return message;
        Map<String, String> map = table();
        String exact = map.get(message);
        if (exact != null) return exact;
        if (map.isEmpty()) return message;
        String lang = language();
        if (patterns == null || !lang.equals(patternsFor)) {
            java.util.List<Object[]> list = new java.util.ArrayList<>();
            for (Map.Entry<String, String> entry : map.entrySet()) {
                String key = entry.getKey();
                if (!key.contains("{0}")) continue;
                StringBuilder regex = new StringBuilder("^");
                java.util.regex.Matcher m = java.util.regex.Pattern.compile("\\{(\\d)\\}").matcher(key);
                int last = 0;
                java.util.List<Integer> order = new java.util.ArrayList<>();
                while (m.find()) {
                    regex.append(java.util.regex.Pattern.quote(key.substring(last, m.start()))).append("(.+?)");
                    order.add(Integer.parseInt(m.group(1)));
                    last = m.end();
                }
                regex.append(java.util.regex.Pattern.quote(key.substring(last))).append("$");
                list.add(new Object[]{java.util.regex.Pattern.compile(regex.toString(), java.util.regex.Pattern.DOTALL), order, entry.getValue()});
            }
            patterns = list;
            patternsFor = lang;
        }
        for (Object[] item : patterns) {
            java.util.regex.Matcher m = ((java.util.regex.Pattern) item[0]).matcher(message);
            if (!m.matches()) continue;
            @SuppressWarnings("unchecked")
            java.util.List<Integer> order = (java.util.List<Integer>) item[1];
            String out = (String) item[2];
            for (int i = 0; i < order.size(); i++) {
                out = out.replace("{" + order.get(i) + "}", m.group(i + 1));
            }
            return out;
        }
        return message;
    }

    /** Traduz uma frase com marcadores {0}, {1}… e troca pelos valores. */
    public static String f(String pt, Object... args) {
        String text = t(pt);
        for (int i = 0; i < args.length; i++) {
            text = text.replace("{" + i + "}", String.valueOf(args[i]));
        }
        return text;
    }
}

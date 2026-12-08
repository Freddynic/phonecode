package com.phonecode.app;

/** Erro de leitura do QR/link, com mensagem pronta para mostrar ao usuário. */
public final class InvalidLinkException extends Exception {
    public InvalidLinkException(String message) {
        super(message);
    }
}

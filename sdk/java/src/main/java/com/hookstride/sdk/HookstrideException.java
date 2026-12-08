package com.hookstride.sdk;

import java.io.IOException;

/** An HTTP rejection; deliberately excludes provider response bodies and secrets. */
public final class HookstrideException extends IOException {
    private static final long serialVersionUID = 1L;
    private final int status;

    HookstrideException(int status) {
        super("Hookstride event request failed (HTTP " + status + ").");
        this.status = status;
    }

    public int status() { return status; }
}

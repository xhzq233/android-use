package io.github.xhzq233.androiduse;

import android.app.UiAutomation;
import android.os.Process;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import com.android.uiautomator.core.UiDevice;
import com.android.uiautomator.testrunner.UiAutomatorTestCase;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileWriter;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Field;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.concurrent.atomic.AtomicBoolean;

public final class UiAutomationServerTest extends UiAutomatorTestCase {
    public static final int PORT = 27183;

    private static final int PROTOCOL_VERSION = 3;
    private static final int IDLE_TIMEOUT_MS = 2 * 60 * 1000;
    private static final int REQUEST_TIMEOUT_MS = 2 * 1000;
    private static final int STARTUP_TIMEOUT_MS = 5 * 1000;
    private static final int DUMP_TIMEOUT_MS = 5 * 1000;
    private static final int MAX_REQUEST_BYTES = 4096;
    private static final int MAX_GESTURE_DURATION_MS = 15_000;
    private static final int MAX_GESTURE_HOLD_MS = 5_000;
    private static final int MAX_GESTURE_STEPS = 1_000;
    private static final int GESTURE_WATCHDOG_SLACK_MS = 5_000;
    private static final long MAX_HIERARCHY_BYTES = 32L * 1024 * 1024;
    private static final String DUMPER_CLASS =
            "com.android.uiautomator.core.AccessibilityNodeInfoDumper";
    private static final String HIERARCHY_FILE =
            "/data/local/tmp/android-use-ui-hierarchy.xml";
    private static final String PID_FILE =
            "/data/local/tmp/android-use-ui-server.pid";

    private String buildHash = "-";
    private String sessionToken;

    public void testServe() throws Exception {
        String requestedBuildHash = getParams().getString("androidUseBuild");
        if (requestedBuildHash != null && requestedBuildHash.matches("[0-9a-f]{64}")) {
            buildHash = requestedBuildHash;
        }
        sessionToken = getParams().getString("androidUseToken");
        if (sessionToken == null || !sessionToken.matches("[0-9a-f]{64}")) {
            throw new IllegalArgumentException("androidUseToken must be 64 lowercase hex characters");
        }
        File hierarchyFile = new File(HIERARCHY_FILE);
        File pidFile = new File(PID_FILE);
        ServerSocket server = new ServerSocket();
        AtomicBoolean startupComplete = new AtomicBoolean(false);
        Thread startupWatchdog = processWatchdog(
                startupComplete,
                STARTUP_TIMEOUT_MS,
                "android-use-startup-watchdog"
        );
        try {
            UiDevice device = getUiDevice();
            preserveAccessibilityServices(device);
            UiAutomation automation = uiAutomation(device);
            server.setReuseAddress(true);
            server.bind(
                    new InetSocketAddress(InetAddress.getByName("127.0.0.1"), PORT),
                    1
            );
            server.setSoTimeout(IDLE_TIMEOUT_MS);
            hierarchyFile.delete();
            writePidFile(pidFile);
            startupComplete.set(true);
            startupWatchdog.interrupt();
            boolean running = true;
            while (running) {
                try {
                    Socket client = server.accept();
                    try {
                        client.setSoTimeout(REQUEST_TIMEOUT_MS);
                        running = handleRequest(device, automation, hierarchyFile, client);
                    } finally {
                        client.close();
                    }
                } catch (SocketTimeoutException timeout) {
                    running = false;
                }
            }
        } finally {
            startupComplete.set(true);
            startupWatchdog.interrupt();
            hierarchyFile.delete();
            deletePidFileIfOwned(pidFile);
            server.close();
        }
    }

    private boolean handleRequest(
            UiDevice device,
            UiAutomation automation,
            File hierarchyFile,
            Socket client
    ) throws IOException {
        OutputStream output = client.getOutputStream();
        String request;
        try {
            request = readLine(client.getInputStream());
        } catch (IOException error) {
            writeError(output, error);
            return true;
        }

        String command = authenticate(request);
        if (command == null) {
            writeAscii(output, "ERR unauthorized\n");
            return true;
        }

        if ("PING".equals(command)) {
            writeAscii(
                    output,
                    "OK " + PROTOCOL_VERSION + " " + Process.myPid()
                            + " " + buildHash
                            + " " + device.getDisplayWidth()
                            + " " + device.getDisplayHeight()
                            + " " + device.getDisplayRotation() + "\n"
            );
            return true;
        }
        if ("DUMP 0".equals(command) || "DUMP 1".equals(command)) {
            AtomicBoolean complete = new AtomicBoolean(false);
            Thread watchdog = processWatchdog(
                    complete,
                    DUMP_TIMEOUT_MS,
                    "android-use-dump-watchdog"
            );
            try {
                device.setCompressedLayoutHeirarchy(command.endsWith("1"));
                device.waitForIdle(500);
                hierarchyFile.delete();
                dumpHierarchy(device, hierarchyFile);
                long hierarchyLength = hierarchyFile.length();
                if (hierarchyLength < 1) {
                    throw new IOException("UI hierarchy file is empty");
                }
                if (hierarchyLength > MAX_HIERARCHY_BYTES) {
                    throw new IOException(
                            "UI hierarchy exceeds " + MAX_HIERARCHY_BYTES + " bytes"
                    );
                }
                writeAscii(
                        output,
                        "OK " + hierarchyLength + " " + PROTOCOL_VERSION
                                + " " + buildHash + "\n"
                );
                streamFile(output, hierarchyFile, hierarchyLength);
            } catch (Exception error) {
                writeError(output, error);
            } finally {
                hierarchyFile.delete();
                complete.set(true);
                watchdog.interrupt();
            }
            return true;
        }
        if (command.startsWith("DRAG ")) {
            handleDrag(automation, output, command);
            return true;
        }
        if (command.startsWith("GESTURE2 ")) {
            handleGesture2(automation, output, command);
            return true;
        }
        if ("SHUTDOWN".equals(command)) {
            writeAscii(output, "OK\n");
            return false;
        }

        writeAscii(output, "ERR unsupported request\n");
        return true;
    }

    private void handleDrag(
            UiAutomation automation,
            OutputStream output,
            String command
    ) throws IOException {
        String[] parts = command.split(" ");
        if (parts.length != 9) {
            writeAscii(output, "ERR invalid DRAG arguments\n");
            return;
        }
        float x1;
        float y1;
        float x2;
        float y2;
        int durationMs;
        int steps;
        int startHoldMs;
        int endHoldMs;
        try {
            x1 = parseNonNegativeFloat(parts[1], "x1");
            y1 = parseNonNegativeFloat(parts[2], "y1");
            x2 = parseNonNegativeFloat(parts[3], "x2");
            y2 = parseNonNegativeFloat(parts[4], "y2");
            durationMs = parseIntRange(parts[5], 0, MAX_GESTURE_DURATION_MS, "durationMs");
            steps = parseIntRange(parts[6], 1, MAX_GESTURE_STEPS, "steps");
            startHoldMs = parseIntRange(parts[7], 0, MAX_GESTURE_HOLD_MS, "startHoldMs");
            endHoldMs = parseIntRange(parts[8], 0, MAX_GESTURE_HOLD_MS, "endHoldMs");
        } catch (IllegalArgumentException error) {
            writeError(output, error);
            return;
        }

        int totalMs = durationMs + startHoldMs + endHoldMs;
        AtomicBoolean complete = new AtomicBoolean(false);
        Thread watchdog = processWatchdog(
                complete,
                totalMs + GESTURE_WATCHDOG_SLACK_MS,
                "android-use-gesture-watchdog"
        );
        try {
            long startedAt = SystemClock.uptimeMillis();
            performDrag(
                    automation,
                    x1,
                    y1,
                    x2,
                    y2,
                    durationMs,
                    steps,
                    startHoldMs,
                    endHoldMs
            );
            long elapsedMs = Math.max(0L, SystemClock.uptimeMillis() - startedAt);
            writeAscii(output, "OK " + PROTOCOL_VERSION + " " + elapsedMs + "\n");
        } catch (Exception error) {
            writeError(output, error);
        } finally {
            complete.set(true);
            watchdog.interrupt();
        }
    }

    private void handleGesture2(
            UiAutomation automation,
            OutputStream output,
            String command
    ) throws IOException {
        String[] parts = command.split(" ");
        if (parts.length != 13) {
            writeAscii(output, "ERR invalid GESTURE2 arguments\n");
            return;
        }
        double cx0;
        double cy0;
        double r0;
        double deg0;
        double cx1;
        double cy1;
        double r1;
        double deg1;
        int durationMs;
        int steps;
        int startHoldMs;
        int endHoldMs;
        try {
            cx0 = parseFiniteDouble(parts[1], "cx0");
            cy0 = parseFiniteDouble(parts[2], "cy0");
            r0 = parseFiniteDouble(parts[3], "r0");
            deg0 = parseFiniteDouble(parts[4], "deg0");
            cx1 = parseFiniteDouble(parts[5], "cx1");
            cy1 = parseFiniteDouble(parts[6], "cy1");
            r1 = parseFiniteDouble(parts[7], "r1");
            deg1 = parseFiniteDouble(parts[8], "deg1");
            if (r0 < 0.0 || r1 < 0.0 || (r0 == 0.0 && r1 == 0.0)) {
                throw new IllegalArgumentException("r0 and r1 must be non-negative and not both zero");
            }
            durationMs = parseIntRange(parts[9], 0, MAX_GESTURE_DURATION_MS, "durationMs");
            steps = parseIntRange(parts[10], 1, MAX_GESTURE_STEPS, "steps");
            startHoldMs = parseIntRange(parts[11], 0, MAX_GESTURE_HOLD_MS, "startHoldMs");
            endHoldMs = parseIntRange(parts[12], 0, MAX_GESTURE_HOLD_MS, "endHoldMs");
        } catch (IllegalArgumentException error) {
            writeError(output, error);
            return;
        }

        int totalMs = durationMs + startHoldMs + endHoldMs;
        AtomicBoolean complete = new AtomicBoolean(false);
        Thread watchdog = processWatchdog(
                complete,
                totalMs + GESTURE_WATCHDOG_SLACK_MS,
                "android-use-gesture-watchdog"
        );
        try {
            long startedAt = SystemClock.uptimeMillis();
            performGesture2(
                    automation,
                    cx0,
                    cy0,
                    r0,
                    deg0,
                    cx1,
                    cy1,
                    r1,
                    deg1,
                    durationMs,
                    steps,
                    startHoldMs,
                    endHoldMs
            );
            long elapsedMs = Math.max(0L, SystemClock.uptimeMillis() - startedAt);
            writeAscii(output, "OK " + PROTOCOL_VERSION + " " + elapsedMs + "\n");
        } catch (Exception error) {
            writeError(output, error);
        } finally {
            complete.set(true);
            watchdog.interrupt();
        }
    }

    private static void performDrag(
            UiAutomation automation,
            float x1,
            float y1,
            float x2,
            float y2,
            int durationMs,
            int steps,
            int startHoldMs,
            int endHoldMs
    ) throws IOException {
        MotionEvent.PointerProperties[] props1 = new MotionEvent.PointerProperties[] {
                pointerProps(0)
        };
        long downTime = SystemClock.uptimeMillis();
        long lastEventTime = downTime;
        float lastX = x1;
        float lastY = y1;
        boolean pointerDown = false;
        boolean finished = false;
        try {
            injectOrThrow(
                    automation,
                    obtainTouchEvent(
                            downTime,
                            lastEventTime,
                            MotionEvent.ACTION_DOWN,
                            1,
                            props1,
                            new MotionEvent.PointerCoords[] {pointerCoords(x1, y1)}
                    )
            );
            pointerDown = true;

            if (startHoldMs > 0) {
                SystemClock.sleep(startHoldMs);
            }

            long moveOrigin = SystemClock.uptimeMillis();
            for (int step = 1; step <= steps; step++) {
                long targetTime = moveOrigin + Math.round((double) durationMs * step / steps);
                long now = SystemClock.uptimeMillis();
                if (targetTime > now) {
                    SystemClock.sleep(targetTime - now);
                    now = SystemClock.uptimeMillis();
                }
                lastEventTime = Math.max(lastEventTime, now);
                float x;
                float y;
                if (step == steps) {
                    x = x2;
                    y = y2;
                } else {
                    double t = (double) step / steps;
                    x = (float) (x1 + (x2 - x1) * t);
                    y = (float) (y1 + (y2 - y1) * t);
                }
                lastX = x;
                lastY = y;
                injectOrThrow(
                        automation,
                        obtainTouchEvent(
                                downTime,
                                lastEventTime,
                                MotionEvent.ACTION_MOVE,
                                1,
                                props1,
                                new MotionEvent.PointerCoords[] {pointerCoords(x, y)}
                        )
                );
            }

            if (endHoldMs > 0) {
                SystemClock.sleep(endHoldMs);
            }

            lastEventTime = Math.max(lastEventTime, SystemClock.uptimeMillis());
            injectOrThrow(
                    automation,
                    obtainTouchEvent(
                            downTime,
                            lastEventTime,
                            MotionEvent.ACTION_UP,
                            1,
                            props1,
                            new MotionEvent.PointerCoords[] {pointerCoords(x2, y2)}
                    )
            );
            pointerDown = false;
            finished = true;
        } finally {
            if (!finished && pointerDown) {
                long cancelTime = Math.max(lastEventTime, SystemClock.uptimeMillis());
                injectCancelQuietly(
                        automation,
                        obtainTouchEvent(
                                downTime,
                                cancelTime,
                                MotionEvent.ACTION_CANCEL,
                                1,
                                props1,
                                new MotionEvent.PointerCoords[] {pointerCoords(lastX, lastY)}
                        )
                );
            }
        }
    }

    private static void performGesture2(
            UiAutomation automation,
            double cx0,
            double cy0,
            double r0,
            double deg0,
            double cx1,
            double cy1,
            double r1,
            double deg1,
            int durationMs,
            int steps,
            int startHoldMs,
            int endHoldMs
    ) throws IOException {
        MotionEvent.PointerProperties[] props1 = new MotionEvent.PointerProperties[] {
                pointerProps(0)
        };
        MotionEvent.PointerProperties[] props2 = new MotionEvent.PointerProperties[] {
                pointerProps(0),
                pointerProps(1)
        };

        double startRad = Math.toRadians(deg0);
        double startDx = r0 * Math.cos(startRad);
        double startDy = r0 * Math.sin(startRad);
        float startX0 = (float) (cx0 + startDx);
        float startY0 = (float) (cy0 + startDy);
        float startX1 = (float) (cx0 - startDx);
        float startY1 = (float) (cy0 - startDy);

        double endRad = Math.toRadians(deg1);
        double endDx = r1 * Math.cos(endRad);
        double endDy = r1 * Math.sin(endRad);
        float endX0 = (float) (cx1 + endDx);
        float endY0 = (float) (cy1 + endDy);
        float endX1 = (float) (cx1 - endDx);
        float endY1 = (float) (cy1 - endDy);

        long downTime = SystemClock.uptimeMillis();
        long lastEventTime = downTime;
        float lastX0 = startX0;
        float lastY0 = startY0;
        float lastX1 = startX1;
        float lastY1 = startY1;
        int pointersDown = 0;
        boolean finished = false;
        try {
            injectOrThrow(
                    automation,
                    obtainTouchEvent(
                            downTime,
                            lastEventTime,
                            MotionEvent.ACTION_DOWN,
                            1,
                            props1,
                            new MotionEvent.PointerCoords[] {pointerCoords(startX0, startY0)}
                    )
            );
            pointersDown = 1;

            lastEventTime = Math.max(lastEventTime, SystemClock.uptimeMillis());
            injectOrThrow(
                    automation,
                    obtainTouchEvent(
                            downTime,
                            lastEventTime,
                            MotionEvent.ACTION_POINTER_DOWN
                                    | (1 << MotionEvent.ACTION_POINTER_INDEX_SHIFT),
                            2,
                            props2,
                            new MotionEvent.PointerCoords[] {
                                    pointerCoords(startX0, startY0),
                                    pointerCoords(startX1, startY1)
                            }
                    )
            );
            pointersDown = 2;

            if (startHoldMs > 0) {
                SystemClock.sleep(startHoldMs);
            }

            long moveOrigin = SystemClock.uptimeMillis();
            for (int step = 1; step <= steps; step++) {
                long targetTime = moveOrigin + Math.round((double) durationMs * step / steps);
                long now = SystemClock.uptimeMillis();
                if (targetTime > now) {
                    SystemClock.sleep(targetTime - now);
                    now = SystemClock.uptimeMillis();
                }
                lastEventTime = Math.max(lastEventTime, now);
                float x0;
                float y0;
                float x1;
                float y1;
                if (step == steps) {
                    x0 = endX0;
                    y0 = endY0;
                    x1 = endX1;
                    y1 = endY1;
                } else {
                    double t = (double) step / steps;
                    double cx = cx0 + (cx1 - cx0) * t;
                    double cy = cy0 + (cy1 - cy0) * t;
                    double r = r0 + (r1 - r0) * t;
                    double deg = deg0 + (deg1 - deg0) * t;
                    double rad = Math.toRadians(deg);
                    double dx = r * Math.cos(rad);
                    double dy = r * Math.sin(rad);
                    x0 = (float) (cx + dx);
                    y0 = (float) (cy + dy);
                    x1 = (float) (cx - dx);
                    y1 = (float) (cy - dy);
                }
                lastX0 = x0;
                lastY0 = y0;
                lastX1 = x1;
                lastY1 = y1;
                injectOrThrow(
                        automation,
                        obtainTouchEvent(
                                downTime,
                                lastEventTime,
                                MotionEvent.ACTION_MOVE,
                                2,
                                props2,
                                new MotionEvent.PointerCoords[] {
                                        pointerCoords(x0, y0),
                                        pointerCoords(x1, y1)
                                }
                        )
                );
            }

            if (endHoldMs > 0) {
                SystemClock.sleep(endHoldMs);
            }

            lastEventTime = Math.max(lastEventTime, SystemClock.uptimeMillis());
            injectOrThrow(
                    automation,
                    obtainTouchEvent(
                            downTime,
                            lastEventTime,
                            MotionEvent.ACTION_POINTER_UP
                                    | (1 << MotionEvent.ACTION_POINTER_INDEX_SHIFT),
                            2,
                            props2,
                            new MotionEvent.PointerCoords[] {
                                    pointerCoords(endX0, endY0),
                                    pointerCoords(endX1, endY1)
                            }
                    )
            );
            pointersDown = 1;

            lastEventTime = Math.max(lastEventTime, SystemClock.uptimeMillis());
            injectOrThrow(
                    automation,
                    obtainTouchEvent(
                            downTime,
                            lastEventTime,
                            MotionEvent.ACTION_UP,
                            1,
                            props1,
                            new MotionEvent.PointerCoords[] {pointerCoords(endX0, endY0)}
                    )
            );
            pointersDown = 0;
            finished = true;
        } finally {
            if (!finished && pointersDown > 0) {
                long cancelTime = Math.max(lastEventTime, SystemClock.uptimeMillis());
                if (pointersDown == 2) {
                    injectCancelQuietly(
                            automation,
                            obtainTouchEvent(
                                    downTime,
                                    cancelTime,
                                    MotionEvent.ACTION_CANCEL,
                                    2,
                                    props2,
                                    new MotionEvent.PointerCoords[] {
                                            pointerCoords(lastX0, lastY0),
                                            pointerCoords(lastX1, lastY1)
                                    }
                            )
                    );
                } else {
                    injectCancelQuietly(
                            automation,
                            obtainTouchEvent(
                                    downTime,
                                    cancelTime,
                                    MotionEvent.ACTION_CANCEL,
                                    1,
                                    props1,
                                    new MotionEvent.PointerCoords[] {pointerCoords(lastX0, lastY0)}
                            )
                    );
                }
            }
        }
    }

    private static MotionEvent.PointerProperties pointerProps(int id) {
        MotionEvent.PointerProperties props = new MotionEvent.PointerProperties();
        props.id = id;
        props.toolType = MotionEvent.TOOL_TYPE_FINGER;
        return props;
    }

    private static MotionEvent.PointerCoords pointerCoords(float x, float y) {
        MotionEvent.PointerCoords coords = new MotionEvent.PointerCoords();
        coords.x = x;
        coords.y = y;
        coords.pressure = 1.0f;
        coords.size = 0.05f;
        return coords;
    }

    private static MotionEvent obtainTouchEvent(
            long downTime,
            long eventTime,
            int action,
            int pointerCount,
            MotionEvent.PointerProperties[] properties,
            MotionEvent.PointerCoords[] coords
    ) {
        return MotionEvent.obtain(
                downTime,
                eventTime,
                action,
                pointerCount,
                properties,
                coords,
                0,
                0,
                1.0f,
                1.0f,
                0,
                0,
                InputDevice.SOURCE_TOUCHSCREEN,
                0
        );
    }

    private static void injectOrThrow(UiAutomation automation, MotionEvent event)
            throws IOException {
        if (event == null) {
            throw new IOException("MotionEvent.obtain returned null");
        }
        try {
            if (!automation.injectInputEvent(event, true)) {
                throw new IOException(
                        "UiAutomation.injectInputEvent returned false "
                                + "(check USB debugging security settings or conflicting UiAutomation clients)"
                );
            }
        } finally {
            event.recycle();
        }
    }

    private static void injectCancelQuietly(UiAutomation automation, MotionEvent event) {
        if (event == null) {
            return;
        }
        try {
            automation.injectInputEvent(event, true);
        } catch (Throwable ignored) {
            // Best-effort cleanup so virtual fingers do not stay stuck.
        } finally {
            event.recycle();
        }
    }

    private static float parseNonNegativeFloat(String raw, String name) {
        double value = parseFiniteDouble(raw, name);
        if (value < 0.0) {
            throw new IllegalArgumentException(name + " must be non-negative");
        }
        return (float) value;
    }

    private static double parseFiniteDouble(String raw, String name) {
        double value;
        try {
            value = Double.parseDouble(raw);
        } catch (NumberFormatException error) {
            throw new IllegalArgumentException(name + " must be a number");
        }
        if (Double.isNaN(value) || Double.isInfinite(value)) {
            throw new IllegalArgumentException(name + " must be finite");
        }
        return value;
    }

    private static int parseIntRange(String raw, int min, int max, String name) {
        int value;
        try {
            value = Integer.parseInt(raw);
        } catch (NumberFormatException error) {
            throw new IllegalArgumentException(name + " must be an integer");
        }
        if (value < min || value > max) {
            throw new IllegalArgumentException(name + " must be between " + min + " and " + max);
        }
        return value;
    }

    private String authenticate(String request) {
        String prefix = "AUTH ";
        if (!request.startsWith(prefix)) {
            return null;
        }
        int tokenEnd = request.indexOf(' ', prefix.length());
        if (tokenEnd < 0) {
            return null;
        }
        String suppliedToken = request.substring(prefix.length(), tokenEnd);
        boolean matches = MessageDigest.isEqual(
                suppliedToken.getBytes(StandardCharsets.US_ASCII),
                sessionToken.getBytes(StandardCharsets.US_ASCII)
        );
        return matches ? request.substring(tokenEnd + 1) : null;
    }

    private static Thread processWatchdog(
            final AtomicBoolean complete,
            final int timeoutMillis,
            String name
    ) {
        Thread watchdog = new Thread(
                new Runnable() {
                    @Override
                    public void run() {
                        try {
                            Thread.sleep(timeoutMillis);
                        } catch (InterruptedException finished) {
                            return;
                        }
                        if (!complete.get()) {
                            Process.killProcess(Process.myPid());
                        }
                    }
                },
                name
        );
        watchdog.setDaemon(true);
        watchdog.start();
        return watchdog;
    }

    private void dumpHierarchy(UiDevice device, File hierarchyFile) throws Exception {
        AccessibilityNodeInfo root = rootNode(device);
        if (root == null) {
            throw new IOException("UI hierarchy root is unavailable");
        }
        try {
            Class<?> dumper = Class.forName(DUMPER_CLASS);
            Method dump;
            Object[] arguments;
            try {
                dump = dumper.getMethod(
                        "dumpWindowToFile",
                        AccessibilityNodeInfo.class,
                        File.class,
                        Integer.TYPE,
                        Integer.TYPE,
                        Integer.TYPE
                );
                arguments = new Object[] {
                        root,
                        hierarchyFile,
                        device.getDisplayRotation(),
                        device.getDisplayWidth(),
                        device.getDisplayHeight()
                };
            } catch (NoSuchMethodException ignored) {
                dump = dumper.getMethod(
                        "dumpWindowToFile",
                        AccessibilityNodeInfo.class,
                        File.class
                );
                arguments = new Object[] {root, hierarchyFile};
            }
            try {
                dump.invoke(null, arguments);
            } catch (InvocationTargetException error) {
                Throwable cause = error.getCause();
                if (cause instanceof Exception) {
                    throw (Exception) cause;
                }
                throw error;
            }
        } finally {
            root.recycle();
        }
    }

    private static AccessibilityNodeInfo rootNode(UiDevice device) throws Exception {
        Object bridge = automatorBridge(device);
        Method getRoot = bridge.getClass().getMethod("getRootInActiveWindow");
        return (AccessibilityNodeInfo) getRoot.invoke(bridge);
    }

    private static Object automatorBridge(UiDevice device) throws Exception {
        Method getBridge = UiDevice.class.getDeclaredMethod("getAutomatorBridge");
        getBridge.setAccessible(true);
        return getBridge.invoke(device);
    }

    private static UiAutomation uiAutomation(UiDevice device) throws Exception {
        Object bridge = automatorBridge(device);
        Field automationField = findField(bridge.getClass(), "mUiAutomation");
        automationField.setAccessible(true);
        UiAutomation automation = (UiAutomation) automationField.get(bridge);
        if (automation == null) {
            throw new IOException("UiAutomation instance is unavailable");
        }
        return automation;
    }

    private static void preserveAccessibilityServices(UiDevice device) throws Exception {
        UiAutomation automation = uiAutomation(device);

        Method disconnect = UiAutomation.class.getDeclaredMethod("disconnect");
        Method connect = UiAutomation.class.getDeclaredMethod("connect", Integer.TYPE);
        Method legacyConnect = UiAutomation.class.getDeclaredMethod("connect");
        disconnect.setAccessible(true);
        connect.setAccessible(true);
        legacyConnect.setAccessible(true);

        disconnect.invoke(automation);
        try {
            connect.invoke(
                    automation,
                    UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES
            );
        } catch (Exception error) {
            try {
                legacyConnect.invoke(automation);
            } catch (Exception reconnectError) {
                error.addSuppressed(reconnectError);
            }
            throw error;
        }
    }

    private static Field findField(Class<?> type, String name) throws NoSuchFieldException {
        Class<?> current = type;
        while (current != null) {
            try {
                return current.getDeclaredField(name);
            } catch (NoSuchFieldException ignored) {
                current = current.getSuperclass();
            }
        }
        throw new NoSuchFieldException(name);
    }

    private static void writePidFile(File pidFile) throws IOException {
        FileWriter writer = new FileWriter(pidFile, false);
        try {
            writer.write(Integer.toString(Process.myPid()));
            writer.write("\n");
        } finally {
            writer.close();
        }
    }

    private static void deletePidFileIfOwned(File pidFile) {
        if (!pidFile.isFile()) {
            return;
        }
        try {
            String value = new String(
                    readSmallFile(pidFile, 64),
                    StandardCharsets.US_ASCII
            ).trim();
            if (value.equals(Integer.toString(Process.myPid()))) {
                pidFile.delete();
            }
        } catch (IOException ignored) {
            // A stale PID file is validated against /proc before host-side cleanup.
        }
    }

    private static String readLine(InputStream input) throws IOException {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        while (bytes.size() < MAX_REQUEST_BYTES) {
            int value = input.read();
            if (value < 0 || value == '\n') {
                return new String(bytes.toByteArray(), StandardCharsets.US_ASCII).trim();
            }
            bytes.write(value);
        }
        throw new IOException("request is too long");
    }

    private static byte[] readSmallFile(File file, int limit) throws IOException {
        if (file.length() > limit) {
            throw new IOException("file is too large");
        }
        FileInputStream input = new FileInputStream(file);
        try {
            ByteArrayOutputStream output = new ByteArrayOutputStream(limit);
            byte[] buffer = new byte[Math.min(limit, 1024)];
            int count;
            while ((count = input.read(buffer)) >= 0) {
                if (output.size() + count > limit) {
                    throw new IOException("file is too large");
                }
                output.write(buffer, 0, count);
            }
            return output.toByteArray();
        } finally {
            input.close();
        }
    }

    private static void streamFile(
            OutputStream output,
            File file,
            long expectedLength
    ) throws IOException {
        FileInputStream input = new FileInputStream(file);
        long written = 0;
        try {
            byte[] buffer = new byte[16 * 1024];
            int count;
            while ((count = input.read(buffer)) >= 0) {
                written += count;
                if (written > expectedLength) {
                    throw new IOException("UI hierarchy changed while streaming");
                }
                output.write(buffer, 0, count);
            }
        } finally {
            input.close();
        }
        if (written != expectedLength) {
            throw new IOException("UI hierarchy changed while streaming");
        }
        output.flush();
    }

    private static void writeError(OutputStream output, Throwable error) throws IOException {
        String message = error.getClass().getSimpleName() + ": " + error.getMessage();
        writeAscii(output, "ERR " + message.replace('\n', ' ') + "\n");
    }

    private static void writeAscii(OutputStream output, String value) throws IOException {
        output.write(value.getBytes(StandardCharsets.UTF_8));
        output.flush();
    }
}

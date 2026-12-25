package app.dailynews;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.ImageFormat;
import android.graphics.SurfaceTexture;
import android.hardware.Camera;
import android.os.Bundle;
import android.view.Gravity;
import android.view.TextureView;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.ReaderException;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;
import java.io.IOException;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Reads the luminance plane locally. Preview frames only live until the next scan. */
@SuppressWarnings("deprecation")
public final class ScanActivity extends Activity implements TextureView.SurfaceTextureListener {
    private static final int CAMERA_PERMISSION = 1;
    private final ExecutorService decoder = Executors.newSingleThreadExecutor();
    private FrameLayout frame;
    private TextureView preview;
    private TextView instruction;
    private Camera camera;
    private Camera.Size size;
    private boolean resumed;
    private int angle;

    @Override protected void onCreate(Bundle state) {
        Palette palette = Palette.load(this);
        super.onCreate(state);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        instruction = new TextView(this);
        instruction.setText("Point the camera at the QR code in desktop Phone sync.");
        instruction.setGravity(Gravity.CENTER);
        int margin = (int)(16 * getResources().getDisplayMetrics().density);
        instruction.setPadding(margin, margin, margin, margin);
        layout.addView(instruction);
        frame = new FrameLayout(this);
        frame.setBackgroundColor(palette.preview);
        preview = new TextureView(this);
        preview.setSurfaceTextureListener(this);
        frame.addView(preview, new FrameLayout.LayoutParams(-1, -1, Gravity.CENTER));
        layout.addView(frame, new LinearLayout.LayoutParams(-1, 0, 1));
        Button cancel = new Button(this);
        cancel.setText("Back to pairing");
        cancel.setOnClickListener(v -> finish());
        layout.addView(cancel);
        setContentView(layout);
        layout.setOnApplyWindowInsetsListener((v, insets) -> {
            android.graphics.Insets bars = insets.getInsets(android.view.WindowInsets.Type.systemBars()
                | android.view.WindowInsets.Type.displayCutout());
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            return insets;
        });
        getWindow().setDecorFitsSystemWindows(false);
        if (state == null && !permitted())
            requestPermissions(new String[]{Manifest.permission.CAMERA}, CAMERA_PERMISSION);
    }

    private boolean permitted() {
        return checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED;
    }
    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request == CAMERA_PERMISSION) {
            if (permitted()) open();
            else fallback("Camera permission is needed to scan. You can paste the pairing link instead.");
        }
    }
    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        open();
    }
    @Override protected void onPause() {
        resumed = false;
        closeCamera();
        super.onPause();
    }
    @Override protected void onDestroy() {
        decoder.shutdownNow();
        super.onDestroy();
    }
    @Override public void onSurfaceTextureAvailable(SurfaceTexture surface, int w, int h) { open(); }
    @Override public boolean onSurfaceTextureDestroyed(SurfaceTexture surface) { closeCamera(); return true; }
    @Override public void onSurfaceTextureSizeChanged(SurfaceTexture surface, int w, int h) {}
    @Override public void onSurfaceTextureUpdated(SurfaceTexture surface) {}

    private void open() {
        if (!resumed || !preview.isAvailable() || !permitted() || isFinishing() || camera != null) return;
        try {
            Camera.CameraInfo info = new Camera.CameraInfo();
            int count = Camera.getNumberOfCameras();
            if (count == 0) throw new IOException("No camera");
            int id = 0;
            for (int i = 0; i < count; i++) {
                Camera.getCameraInfo(i, info);
                if (info.facing == Camera.CameraInfo.CAMERA_FACING_BACK) { id = i; break; }
            }
            Camera.getCameraInfo(id, info);
            camera = Camera.open(id);
            int rotation = getDisplay().getRotation() * 90;
            angle = info.facing == Camera.CameraInfo.CAMERA_FACING_FRONT
                    ? (360 - (info.orientation + rotation) % 360) % 360
                    : (info.orientation - rotation + 360) % 360;
            camera.setDisplayOrientation(angle);
            Camera.Parameters p = camera.getParameters();
            List<Camera.Size> sizes = p.getSupportedPreviewSizes();
            size = Collections.min(sizes, (a,b) -> Long.compare(
                    Math.abs((long)a.width*a.height - 1280*720), Math.abs((long)b.width*b.height - 1280*720)));
            p.setPreviewSize(size.width, size.height);
            p.setPreviewFormat(ImageFormat.NV21);
            List<String> focus = p.getSupportedFocusModes();
            if (focus != null && focus.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE))
                p.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);
            camera.setParameters(p);
            camera.setPreviewTexture(preview.getSurfaceTexture());
            int w = angle % 180 == 0 ? size.width : size.height;
            int h = angle % 180 == 0 ? size.height : size.width;
            float scale = Math.min((float)frame.getWidth()/w, (float)frame.getHeight()/h);
            preview.setLayoutParams(new FrameLayout.LayoutParams(Math.round(w*scale), Math.round(h*scale), Gravity.CENTER));
            camera.startPreview();
            nextFrame();
        } catch (IOException | RuntimeException e) {
            fallback("Camera unavailable. Check camera access, or paste the pairing link.");
        }
    }

    private void nextFrame() {
        Camera active = camera;
        if (active == null || isFinishing()) return;
        int width = size.width, height = size.height;
        active.setOneShotPreviewCallback((data, source) -> {
            if (source != camera || isFinishing()) return;
            decoder.execute(() -> {
                String link = null;
                boolean wrongCode = false;
                if (data != null && data.length >= width * height) {
                    PlanarYUVLuminanceSource y = new PlanarYUVLuminanceSource(data, width, height,
                            0, 0, width, height, false);
                    try {
                        String text = new QRCodeReader().decode(new BinaryBitmap(new HybridBinarizer(y))).getText();
                        Sync.Peer.checkCode(text);
                        link = text;
                    } catch (ReaderException noCodeYet) {
                        // Keep scanning.
                    } catch (IOException | IllegalArgumentException invalidLink) {
                        wrongCode = true;
                    }
                }
                String result = link;
                boolean invalid = wrongCode;
                runOnUiThread(() -> {
                    if (camera != source || isFinishing()) return;
                    if (result != null) {
                        setResult(RESULT_OK, new Intent().putExtra("pair", result));
                        finish();
                    } else {
                        if (invalid) instruction.setText("Scan the DailyNews pairing QR shown on your desktop.");
                        preview.postDelayed(() -> { if (camera == source) nextFrame(); }, 120);
                    }
                });
            });
        });
    }

    private void closeCamera() {
        if (camera == null) return;
        Camera old = camera;
        camera = null;
        old.release();
    }
    private void fallback(String message) {
        Toast.makeText(this, message, Toast.LENGTH_LONG).show();
        finish();
    }
}

package ir.bridge.app;

import android.app.*;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.*;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

public class BridgeService extends Service {
    static volatile boolean running = false;
    private PowerManager.WakeLock lock;

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (running) return START_STICKY;
        NotificationManager nm = getSystemService(NotificationManager.class);
        Notification.Builder b;
        if (Build.VERSION.SDK_INT >= 26) {
            nm.createNotificationChannel(new NotificationChannel(
                    "bridge", "پل روبیکا", NotificationManager.IMPORTANCE_LOW));
            b = new Notification.Builder(this, "bridge");
        } else {
            b = new Notification.Builder(this);
        }
        Notification n = b.setContentTitle("پل روبیکا در حال کار است")
                .setSmallIcon(android.R.drawable.stat_notify_sync)
                .setContentIntent(PendingIntent.getActivity(this, 0,
                        new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE))
                .build();
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(1, n);
        }
        lock = getSystemService(PowerManager.class)
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "bridge:run");
        lock.acquire();
        running = true;
        if (!Python.isStarted()) Python.start(new AndroidPlatform(getApplicationContext()));
        String dir = getFilesDir().getAbsolutePath();
        new Thread(() -> {
            try {
                Python.getInstance().getModule("bridge").callAttr("run", dir);
            } catch (Exception e) {
                android.util.Log.e("bridge", "stopped", e);
            } finally {
                running = false;
                stopSelf();
            }
        }).start();
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        if (Python.isStarted()) Python.getInstance().getModule("bridge").callAttr("stop");
        if (lock != null && lock.isHeld()) lock.release();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }
}

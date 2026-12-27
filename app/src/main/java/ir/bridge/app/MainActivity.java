package ir.bridge.app;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.*;
import android.provider.Settings;
import android.text.InputType;
import android.view.View;
import android.widget.*;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.util.concurrent.*;
import org.json.JSONObject;

public class MainActivity extends Activity {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private LinearLayout box;
    private TextView status, log, routeList;
    private EditText source, mine, apiId, apiHash, token, chat, phone, code, password, number;
    private Spinner platform;
    private CheckBox showSource, filterAds;
    private String dir;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        dir = getFilesDir().getAbsolutePath();
        if (!Python.isStarted()) Python.start(new AndroidPlatform(getApplicationContext()));

        box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setLayoutDirection(View.LAYOUT_DIRECTION_RTL);
        box.setPadding(32, 32, 32, 32);
        ScrollView scroll = new ScrollView(this);
        scroll.setFitsSystemWindows(true);
        scroll.addView(box);
        setContentView(scroll);

        status = text("اول VPN را روشن کنید.");
        apiId = field("api_id", false);
        apiHash = field("api_hash", false);
        token = field("توکن ربات روبیکا", true);
        showSource = check("نام منبع زیر هر پست نوشته شود");
        filterAds = check("پیام‌های تبلیغاتی رد شوند");
        text("ورود به تلگرام (اگر قبلاً وارد شده‌اید لازم نیست)");

        phone = field("شماره تلگرام مثل ‎+98912...", false);
        button("ارسال کد ورود", () -> call("send_code", value(phone)));
        code = field("کد ورود", false);
        password = field("رمز دو مرحله‌ای (اگر دارید)", true);
        button("ورود به تلگرام", () -> call("sign_in", value(code), value(password)));

        text("افزودن مسیر: کپی از کانال تلگرام به...");
        source = field("کانال مبدأ تلگرام (بدون @)", false);
        platform = new Spinner(this);
        platform.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item,
                new String[]{"مقصد: روبیکا", "مقصد: تلگرام"}));
        box.addView(platform);
        chat = field("مقصد: chat_id روبیکا یا آیدی کانال تلگرام", false);
        mine = field("امضا: آیدی کانال شما (اختیاری)", false);
        button("پیدا کردن chat_id روبیکا", () -> call("find_chat"));
        button("افزودن مسیر", () -> call("add_route", value(source),
                platform.getSelectedItemPosition() == 0 ? "rubika" : "telegram",
                value(chat), value(mine)));
        routeList = text("");
        number = field("شماره مسیر برای حذف", false);
        button("حذف مسیر", () -> call("remove_route", value(number)));

        button("شروع", () -> {
            if (!save()) return;
            askBattery();
            Intent i = new Intent(this, BridgeService.class);
            if (Build.VERSION.SDK_INT >= 26) startForegroundService(i);
            else startService(i);
            status.setText("شروع شد. می‌توانید از برنامه خارج شوید.");
        });
        button("توقف", () -> {
            stopService(new Intent(this, BridgeService.class));
            status.setText("متوقف شد.");
        });
        button("نمایش گزارش", () -> log.setText(module().callAttr("read_log", dir).toString()));
        log = text("");
        log.setTextIsSelectable(true);

        load();
        if (Build.VERSION.SDK_INT >= 33) {
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 1);
        }
    }

    private PyObject module() { return Python.getInstance().getModule("bridge"); }

    private void call(String name, String... args) {
        if (BridgeService.running) {
            status.setText("اول دکمه توقف را بزنید.");
            return;
        }
        if (!save()) return;
        status.setText("کمی صبر کنید...");
        Object[] all = new Object[args.length + 1];
        all[0] = dir;
        System.arraycopy(args, 0, all, 1, args.length);
        worker.execute(() -> {
            String result;
            try {
                result = module().callAttr(name, all).toString();
            } catch (Exception e) {
                result = "خطا: " + e.getMessage();
            }
            String shown = result;
            ui.post(() -> {
                showRoutes();
                if (name.equals("find_chat") && shown.startsWith("c0") && !shown.contains("\n")) {
                    chat.setText(shown);
                    save();
                    status.setText("chat_id پیدا شد.");
                } else {
                    status.setText(shown);
                }
            });
        });
    }

    private String value(EditText e) { return e.getText().toString().trim(); }

    private boolean save() {
        try {
            JSONObject o = new JSONObject();
            o.put("api_id", value(apiId));
            o.put("api_hash", value(apiHash));
            o.put("token", value(token));
            o.put("show_source", showSource.isChecked());
            o.put("filter_ads", filterAds.isChecked());
            module().callAttr("save_config", dir, o.toString());
            return true;
        } catch (Exception e) {
            status.setText("خطا در ذخیره: " + e.getMessage());
            return false;
        }
    }

    private void load() {
        try {
            JSONObject o = new JSONObject(module().callAttr("load_config", dir).toString());
            apiId.setText(o.optString("api_id"));
            apiHash.setText(o.optString("api_hash"));
            token.setText(o.optString("token"));
            showSource.setChecked(o.optBoolean("show_source", true));
            filterAds.setChecked(o.optBoolean("filter_ads", true));
            showRoutes();
        } catch (Exception e) {
            status.setText("خطا: " + e.getMessage());
        }
    }

    private void askBattery() {
        PowerManager pm = getSystemService(PowerManager.class);
        if (!pm.isIgnoringBatteryOptimizations(getPackageName())) {
            startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:" + getPackageName())));
        }
    }

    private void showRoutes() {
        routeList.setText(module().callAttr("list_routes", dir).toString());
    }

    private CheckBox check(String label) {
        CheckBox c = new CheckBox(this);
        c.setText(label);
        c.setChecked(true);
        box.addView(c);
        return c;
    }

    private TextView text(String s) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setPadding(0, 16, 0, 16);
        box.addView(t);
        return t;
    }

    private EditText field(String hint, boolean secret) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setInputType(secret
                ? InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD
                : InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        box.addView(e);
        return e;
    }

    private void button(String label, Runnable action) {
        Button b = new Button(this);
        b.setText(label);
        b.setOnClickListener(v -> action.run());
        box.addView(b);
    }
}

package com.ytdub.studio;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ContentValues;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.text.InputType;
import android.text.TextUtils;
import android.view.View;
import android.webkit.DownloadListener;
import android.webkit.URLUtil;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * YTDub Studio Android client.
 *
 * Thin WebView shell around the YTDub Studio web app. The Python pipeline
 * (download / transcribe / translate / dub) runs on the host machine; this app
 * connects to the running backend over HTTP and renders the full UI, including
 * video playback and offline-library downloads.
 *
 * Default backend address http://10.0.2.2:8765/ reaches the host machine from
 * the Android emulator. On a physical phone, tap "Server" and enter the
 * computer's LAN address (e.g. http://192.168.1.20:8765/).
 */
public class MainActivity extends Activity {

    public static final String PREFS = "ytdub_prefs";
    public static final String KEY_URL = "server_url";
    public static final String DEFAULT_URL = "http://10.0.2.2:8765/";
    private static final int REQ_WRITE_STORAGE = 41;

    private WebView webView;
    private TextView urlView;
    private ProgressBar progress;
    private boolean dialogOpen;
    private String pendingDownloadUrl;
    private String pendingDownloadDisposition;
    private String pendingDownloadMime;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(0xFF101318);

        // Top bar: current server + quick controls (no layout resources needed).
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setPadding(dp(8), dp(6), dp(8), dp(6));
        bar.setBackgroundColor(0xFF171B22);
        bar.setGravity(android.view.Gravity.CENTER_VERTICAL);

        urlView = new TextView(this);
        urlView.setTextColor(0xFF9AA6B8);
        urlView.setTextSize(12f);
        urlView.setSingleLine(true);
        urlView.setEllipsize(TextUtils.TruncateAt.END);
        LinearLayout.LayoutParams urlLp =
                new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        urlLp.rightMargin = dp(8);
        bar.addView(urlView, urlLp);

        bar.addView(makeButton("Reload", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (webView != null) {
                    webView.reload();
                }
            }
        }));
        bar.addView(makeButton("Server", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                showServerDialog(currentUrl());
            }
        }));
        root.addView(bar);

        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);
        progress.setVisibility(View.GONE);
        root.addView(progress, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(3)));

        webView = new WebView(this);
        root.addView(webView, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));
        setContentView(root);

        configureWeb();
        loadPage(savedInstanceState);
    }

    private Button makeButton(String label, View.OnClickListener listener) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(13f);
        b.setMinWidth(0);
        b.setMinimumWidth(0);
        b.setMinHeight(0);
        b.setMinimumHeight(0);
        b.setPadding(dp(10), dp(4), dp(10), dp(4));
        b.setOnClickListener(listener);
        return b;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private void configureWeb() {
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);              // the SPA is React
        settings.setDomStorageEnabled(true);              // persisted app state
        settings.setMediaPlaybackRequiresUserGesture(false); // allow dubbed-audio playback
        settings.setUseWideViewPort(true);
        settings.setLoadWithOverviewMode(true);
        settings.setSupportZoom(true);
        settings.setBuiltInZoomControls(true);
        settings.setDisplayZoomControls(false);
        settings.setAllowFileAccess(false);              // http(s) only
        settings.setAllowContentAccess(false);
        settings.setCacheMode(WebSettings.LOAD_DEFAULT);
        // Mixed-content policy only applies to https pages; this client talks
        // plain http to the local backend, so the default mode is fine.

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int newProgress) {
                if (newProgress >= 100) {
                    progress.setVisibility(View.GONE);
                } else {
                    progress.setProgress(newProgress);
                    progress.setVisibility(View.VISIBLE);
                }
            }
        });

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                String scheme = uri.getScheme();
                if ("http".equals(scheme) || "https".equals(scheme)) {
                    return false; // keep navigation inside the app
                }
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (Exception e) {
                    toast("No app can open \"" + scheme + "\" links");
                }
                return true;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request,
                                        WebResourceError error) {
                if (request.isForMainFrame()) {
                    // Backend unreachable (wrong address / not running): offer the
                    // server dialog instead of a dead end.
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            showServerDialog(currentUrl());
                        }
                    });
                }
            }

            @Override
            public void onPageFinished(WebView view, final String url) {
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        progress.setVisibility(View.GONE);
                        urlView.setText(url);
                    }
                });
            }
        });

        webView.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent,
                                        String contentDisposition, String mimeType,
                                        long contentLength) {
                if (Build.VERSION.SDK_INT >= 29) {
                    startDownload(url, userAgent, contentDisposition, mimeType);
                } else {
                    if (checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                            != PackageManager.PERMISSION_GRANTED) {
                        pendingDownloadUrl = url;
                        pendingDownloadDisposition = contentDisposition;
                        pendingDownloadMime = mimeType;
                        requestPermissions(
                                new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE},
                                REQ_WRITE_STORAGE);
                        return;
                    }
                    startDownload(url, userAgent, contentDisposition, mimeType);
                }
            }
        });
    }

    private void loadPage(Bundle savedInstanceState) {
        String saved = prefs().getString(KEY_URL, DEFAULT_URL);
        urlView.setText(saved);
        if (savedInstanceState != null && webView.restoreState(savedInstanceState) != null) {
            return; // process-death restore; state already reloaded
        }
        webView.loadUrl(saved);
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        if (webView != null) {
            webView.saveState(outState);
        }
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS, MODE_PRIVATE);
    }

    private String currentUrl() {
        if (webView != null && webView.getUrl() != null) {
            return webView.getUrl();
        }
        return prefs().getString(KEY_URL, DEFAULT_URL);
    }

    private void showServerDialog(String initial) {
        if (dialogOpen) {
            return;
        }
        dialogOpen = true;

        final EditText input = new EditText(this);
        input.setText(initial != null ? initial : DEFAULT_URL);
        input.setSelectAllOnFocus(true);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setHint("http://192.168.1.20:8765/");

        LinearLayout wrap = new LinearLayout(this);
        wrap.setPadding(dp(24), dp(8), dp(24), 0);
        wrap.addView(input, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT));

        new AlertDialog.Builder(this)
                .setTitle("YTDub Studio server")
                .setMessage("Address of your running backend. The phone and the "
                        + "computer must be on the same network.")
                .setView(wrap)
                .setPositiveButton("Connect", new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface dialog, int which) {
                        String url = input.getText().toString().trim();
                        if (!url.isEmpty()) {
                            prefs().edit().putString(KEY_URL, url).apply();
                            urlView.setText(url);
                            webView.loadUrl(url);
                        }
                    }
                })
                .setNegativeButton("Cancel", null)
                .setOnDismissListener(new DialogInterface.OnDismissListener() {
                    @Override
                    public void onDismiss(DialogInterface dialog) {
                        dialogOpen = false;
                    }
                })
                .show();
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions,
                                           int[] grantResults) {
        if (requestCode == REQ_WRITE_STORAGE && pendingDownloadUrl != null) {
            if (grantResults.length > 0
                    && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                startDownload(pendingDownloadUrl, null, pendingDownloadDisposition,
                        pendingDownloadMime);
            } else {
                toast("Storage permission is required to save files");
            }
            pendingDownloadUrl = null;
            pendingDownloadDisposition = null;
            pendingDownloadMime = null;
        }
    }

    /** Streams a download (exported SRT/VTT/media) into the Downloads folder. */
    private void startDownload(final String fileUrl, final String userAgent,
                               final String contentDisposition, final String mimeType) {
        final String name = URLUtil.guessFileName(fileUrl, contentDisposition, mimeType);
        new Thread(new Runnable() {
            @Override
            public void run() {
                HttpURLConnection conn = null;
                InputStream in = null;
                try {
                    conn = (HttpURLConnection) new URL(fileUrl).openConnection();
                    conn.setInstanceFollowRedirects(true);
                    conn.setConnectTimeout(15000);
                    conn.setReadTimeout(60000);
                    if (userAgent != null && !userAgent.isEmpty()) {
                        conn.setRequestProperty("User-Agent", userAgent);
                    }
                    int status = conn.getResponseCode();
                    if (status / 100 != 2) {
                        throw new IOException("HTTP " + status);
                    }
                    in = conn.getInputStream();

                    if (Build.VERSION.SDK_INT >= 29) {
                        ContentValues values = new ContentValues();
                        values.put(MediaStore.Downloads.DISPLAY_NAME, name);
                        String mime = mimeType;
                        if (mime == null || mime.isEmpty()) {
                            mime = mimeFromName(name);
                        }
                        if (mime == null || mime.isEmpty()) {
                            mime = "application/octet-stream";
                        }
                        values.put(MediaStore.Downloads.MIME_TYPE, mime);
                        values.put(MediaStore.Downloads.RELATIVE_PATH,
                                Environment.DIRECTORY_DOWNLOADS);
                        values.put(MediaStore.Downloads.IS_PENDING, 1);
                        Uri uri = getContentResolver().insert(
                                MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
                        if (uri == null) {
                            throw new IOException("could not create a Downloads entry");
                        }
                        OutputStream out = getContentResolver().openOutputStream(uri);
                        if (out == null) {
                            throw new IOException("could not open Downloads stream");
                        }
                        copy(in, out);
                        values.clear();
                        values.put(MediaStore.Downloads.IS_PENDING, 0);
                        getContentResolver().update(uri, values, null, null);
                        toast("Saved to Downloads: " + name);
                    } else {
                        File dir = Environment.getExternalStoragePublicDirectory(
                                Environment.DIRECTORY_DOWNLOADS);
                        if (!dir.exists()) {
                            dir.mkdirs();
                        }
                        File target = uniqueFile(dir, name);
                        copy(in, new FileOutputStream(target));
                        toast("Saved to Downloads: " + target.getName());
                    }
                } catch (Exception e) {
                    toast("Download failed: " + e.getMessage());
                } finally {
                    if (in != null) {
                        try {
                            in.close();
                        } catch (IOException ignored) {
                        }
                    }
                    if (conn != null) {
                        conn.disconnect();
                    }
                }
            }
        }, "ytdub-download").start();
    }

    private static File uniqueFile(File dir, String name) {
        File target = new File(dir, name);
        if (!target.exists()) {
            return target;
        }
        int dot = name.lastIndexOf('.');
        String base = dot > 0 ? name.substring(0, dot) : name;
        String ext = dot > 0 ? name.substring(dot) : "";
        for (int n = 1; n < 1000; n++) {
            File candidate = new File(dir, base + " (" + n + ")" + ext);
            if (!candidate.exists()) {
                return candidate;
            }
        }
        return new File(dir, System.currentTimeMillis() + "_" + name);
    }

    private static String mimeFromName(String name) {
        int dot = name.lastIndexOf('.');
        if (dot < 0 || dot == name.length() - 1) {
            return null;
        }
        String ext = name.substring(dot + 1).toLowerCase(java.util.Locale.ROOT);
        return android.webkit.MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext);
    }

    private static void copy(InputStream in, OutputStream out) throws IOException {
        byte[] buffer = new byte[16384];
        int read;
        while ((read = in.read(buffer)) != -1) {
            out.write(buffer, 0, read);
        }
        out.close();
    }

    private void toast(final String message) {
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                Toast.makeText(MainActivity.this, message, Toast.LENGTH_SHORT).show();
            }
        });
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (webView != null) {
            webView.onResume();
        }
    }

    @Override
    protected void onPause() {
        if (webView != null) {
            webView.onPause();
        }
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.stopLoading();
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }
}

package de.mrdocmoris.metin2;
import android.app.DownloadManager;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Environment;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

@CapacitorPlugin(name="AppUpdater")
public class AppUpdater extends Plugin {
    @PluginMethod
    public void download(PluginCall call) {
        String url = call.getString("url", "");
        if (!url.matches("https://github\\.com/MrDocMoris/Metin2-Multiversum/releases/download/v1\\.[0-9]+/Metin2-Multiversum\\.apk")) {
            call.reject("Ungültige Update-Adresse"); return;
        }
        try {
            DownloadManager dm = (DownloadManager)getContext().getSystemService(Context.DOWNLOAD_SERVICE);
            DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
            req.setTitle("Metin2-Multiversum Update");
            req.setMimeType("application/vnd.android.package-archive");
            req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            req.setDestinationInExternalFilesDir(getContext(), Environment.DIRECTORY_DOWNLOADS, "metin2-" + System.currentTimeMillis() + ".apk");
            long id = dm.enqueue(req);
            com.getcapacitor.JSObject result = new com.getcapacitor.JSObject();
            result.put("id", String.valueOf(id)); call.resolve(result);
        } catch(Exception e) { call.reject("Download konnte nicht gestartet werden"); }
    }
    @PluginMethod
    public void install(PluginCall call) {
        try {
            long id = Long.parseLong(call.getString("id", ""));
            DownloadManager dm = (DownloadManager)getContext().getSystemService(Context.DOWNLOAD_SERVICE);
            Uri uri = dm.getUriForDownloadedFile(id);
            if(uri == null) { call.reject("Download läuft noch oder ist fehlgeschlagen"); return; }
            if(android.os.Build.VERSION.SDK_INT >= 26 && !getContext().getPackageManager().canRequestPackageInstalls()) {
                Intent settings = new Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getContext().getPackageName()));
                getActivity().startActivity(settings);
                call.reject("Bitte Installation aus dieser Quelle erlauben und erneut auf Installieren tippen"); return;
            }
            Intent intent = new Intent(Intent.ACTION_VIEW);
            intent.setDataAndType(uri, "application/vnd.android.package-archive");
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            getActivity().startActivity(intent); call.resolve();
        } catch(Exception e) { call.reject("Installation konnte nicht geöffnet werden"); }
    }
}

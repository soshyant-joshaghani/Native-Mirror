package app.nativemirror.shell;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Intent;
import android.net.Uri;

import com.google.firebase.messaging.FirebaseMessagingService;
import com.google.firebase.messaging.RemoteMessage;

/**
 * Firebase Cloud Messaging, compiled only when the app sets {@code "push": true}.
 *
 * <p>This is the one file in the Android client that depends on anything outside the
 * platform framework, and the reason the push switch is opt-in: it pulls in
 * firebase-messaging, and AndroidX with it.
 *
 * <p>It needs your own Firebase project. Put that project's
 * {@code google-services.json} at {@code assets/<app-id>/google-services.json} and ctrl
 * turns its values into resources at build time — there is no google-services Gradle
 * plugin in this build.
 *
 * <p><b>Untested.</b> The code is written against the documented FCM API but has never
 * been run against a live Firebase project in this repository. Treat the first delivery
 * as the real test.
 *
 * <p>Sending a notification whose payload carries a {@code url} opens that page when the
 * notification is tapped, as long as it is a URL this mirror owns.
 */
public final class MirrorPushService extends FirebaseMessagingService {

    private static final String CHANNEL_ID = "mirror";

    @Override
    public void onNewToken(String token) {
        // The page reads this through window.MirrorBridge.pushToken() and registers it
        // with its own server. The shell deliberately does not phone home itself.
        MirrorPush.setToken(token);
    }

    @Override
    public void onMessageReceived(RemoteMessage message) {
        // A message with a `notification` block is shown by FCM itself while the app is
        // in the background; this covers the data-only and foreground cases.
        final RemoteMessage.Notification payload = message.getNotification();
        final String title = payload != null && payload.getTitle() != null
                ? payload.getTitle()
                : getString(R.string.mirror_app_name);
        String body = payload != null ? payload.getBody() : null;
        if (body == null) {
            body = message.getData().get("body");
        }
        if (body == null) {
            return;
        }
        show(title, body, message.getData().get("url"));
    }

    private void show(String title, String body, String url) {
        final NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager == null) {
            return;
        }
        // API 26+ (this client's minSdk) requires a channel before anything can be posted.
        manager.createNotificationChannel(new NotificationChannel(
                CHANNEL_ID,
                getString(R.string.mirror_app_name),
                NotificationManager.IMPORTANCE_DEFAULT));

        final Intent intent = new Intent(this, MirrorActivity.class);
        intent.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        if (url != null && MirrorConfig.isInternal(this, Uri.parse(url))) {
            // Only our own URLs: a push payload is not allowed to aim the app anywhere.
            intent.setData(Uri.parse(url));
        }

        final Notification notification = new Notification.Builder(this, CHANNEL_ID)
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(new Notification.BigTextStyle().bigText(body))
                .setSmallIcon(R.drawable.ic_notification)
                .setColor(MirrorConfig.primaryColor(this))
                .setAutoCancel(true)
                .setContentIntent(PendingIntent.getActivity(
                        this,
                        0,
                        intent,
                        PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE))
                .build();

        manager.notify((int) (System.currentTimeMillis() % Integer.MAX_VALUE), notification);
    }
}

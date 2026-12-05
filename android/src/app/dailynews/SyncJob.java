package app.dailynews;

import android.app.job.*;
import android.content.*;
import android.net.*;
import java.util.concurrent.TimeUnit;

public final class SyncJob extends JobService {
    static void schedule(Context ctx) {
        JobScheduler scheduler = ctx.getSystemService(JobScheduler.class);
        if (scheduler.getPendingJob(48736) != null)
            return;
        NetworkRequest net =
            new NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build();
        scheduler.schedule(new JobInfo.Builder(48736, new ComponentName(ctx, SyncJob.class))
                .setRequiredNetwork(net)
                .setPeriodic(TimeUnit.MINUTES.toMillis(30))
                .build());
    }
    @Override
    public boolean onStartJob(JobParameters params) {
        String link = Library.get(this).meta("pairing");
        if (link.isEmpty() || Sync.busy.get())
            return false;
        Sync.start(this, link, (ok, msg) -> jobFinished(params, false));
        return true;
    }
    @Override
    public boolean onStopJob(JobParameters params) {
        return false;
    }
}

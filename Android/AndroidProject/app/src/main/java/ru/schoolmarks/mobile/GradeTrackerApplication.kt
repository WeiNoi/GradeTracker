package ru.schoolmarks.mobile

import android.app.Activity
import android.app.Application
import android.os.Bundle

class GradeTrackerApplication : Application(), Application.ActivityLifecycleCallbacks {
    override fun onCreate() {
        super.onCreate()
        registerActivityLifecycleCallbacks(this)
    }

    override fun onActivityResumed(activity: Activity) {
        if (activity is MainActivity) GitHubUpdateController.onMainActivityResumed(activity)
    }

    override fun onActivityPaused(activity: Activity) {
        if (activity is MainActivity) GitHubUpdateController.onMainActivityPaused()
    }

    override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) = Unit
    override fun onActivityStarted(activity: Activity) = Unit
    override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) = Unit
    override fun onActivityStopped(activity: Activity) = Unit
    override fun onActivityDestroyed(activity: Activity) = Unit
}
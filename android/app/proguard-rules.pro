# Keep Android entry points, settings enum names and app models stable across both signatures.
-keep class com.limbuslyric.android.** { *; }
-keep interface com.limbuslyric.android.** { *; }
-keepattributes Signature,InnerClasses,EnclosingMethod,Exceptions,*Annotation*
-keep class kotlin.Metadata { *; }
-keepclassmembers enum com.limbuslyric.android.** {
    public static **[] values();
    public static ** valueOf(java.lang.String);
}

# Retain the names of reachable Compose and HTTP types. Allow unused code to shrink.
# Compose, coroutines and OkHttp consumer rules are merged by AGP.
-keep,allowshrinking,allowoptimization class androidx.compose.** { *; }
-keep,allowshrinking,allowoptimization class okhttp3.** { *; }
-keep,allowshrinking,allowoptimization class okio.** { *; }
-keepnames class okhttp3.internal.publicsuffix.PublicSuffixDatabase
-keepclassmembers class **$WhenMappings { <fields>; }

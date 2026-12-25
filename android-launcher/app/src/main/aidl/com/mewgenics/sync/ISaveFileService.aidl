package com.mewgenics.sync;

interface ISaveFileService {
    String findSavesDir(String baseDir) = 1;
    String listSavFilesJson(String savesDir) = 2;
    boolean copySavesToStaging(String savesDir, String stagingDir) = 3;
    boolean copyStagingToSaves(String stagingDir, String savesDir) = 4;
    boolean isPackageRunning(String packageName) = 5;
    boolean isPackageInForeground(String packageName) = 6;
    boolean launchPackage(String packageName) = 7;
    void destroy() = 16777114;
}

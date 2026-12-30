package com.zhouyp.justdid.ui.theme

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.width
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.SideEffect
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.unit.dp
import androidx.navigation.compose.rememberNavController
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.zhouyp.justdid.data.theme.StrictJson
import com.zhouyp.justdid.data.theme.ThemePackageVerifier
import com.zhouyp.justdid.data.theme.ThemeTrust
import com.zhouyp.justdid.domain.theme.*
import com.zhouyp.justdid.domain.model.*
import com.zhouyp.justdid.domain.repository.*
import com.zhouyp.justdid.ui.home.*
import kotlinx.coroutines.flow.MutableStateFlow
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.nio.file.Files
import java.time.LocalDate
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference

/** Trusted registry overlay; no candidate code nor production data is loaded. */
@RunWith(AndroidJUnit4::class)
class RegistryCandidateTest {
    @get:Rule val compose = createComposeRule()
    private val marker = "Registry fixture literal @{jd_day_title}"
    private val saved = AtomicReference<String?>(null)
    private val connected = MutableStateFlow(false)
    private val pushed = AtomicInteger(0)
    private val today = LocalDate.now()
    private val context get() = InstrumentationRegistry.getInstrumentation().targetContext

    private fun candidate(block: (ThemeSnapshot)->Unit) {
        // Android may expose cacheDir through /data/user/0, a system alias. Use the
        // real canonical app-private path, as the production verifier requires;
        // never weaken its symlink rejection in the isolated test harness.
        val tmp = Files.createTempDirectory(context.cacheDir.canonicalFile.toPath(),"registry-candidate-").toFile().canonicalFile
        assertEquals(tmp.absoluteFile,tmp.canonicalFile)
        try {
            val archive = File(tmp,"candidate.jdtheme")
            InstrumentationRegistry.getInstrumentation().context.assets.open("registry/candidate.jdtheme").use { input ->
                archive.outputStream().use { input.copyTo(it) }
            }
            val validator = ThemeRuntimeValidator(DtcgResolver(),context)
            val verifier = ThemePackageVerifier(ThemeTrust { null },8,validator::validate)
            val denied = File(tmp,"denied").apply { mkdir() }
            assertTrue("Unsigned candidate must not pass verified-only policy",
                runCatching { verifier.verifyAndExtract(archive,denied,false) }.isFailure)
            val snapshot = verifier.verifyAndExtract(archive,File(tmp,"extracted").apply { mkdir() },true)
            assertEquals("unsigned-personal",snapshot.manifest.keyId)
            assertEquals(ThemeVerification.UNVERIFIED,snapshot.verification)
            block(snapshot)
        } finally { tmp.deleteRecursively() }
    }

    @Test fun unsignedCandidateUsesRealAndroidVerifierAndBothAppearances() = candidate { snapshot ->
        ThemeRuntimeValidator(DtcgResolver(),context).validate(snapshot)
    }

    // Evidence is written only into the fresh synthetic test target installed by
    // the registry harness. No system, personal diary or production APP is read.
    private fun captureUi(dark:Boolean,stage:String) {
        val prefix="registry-"+(if(dark)"dark" else "light")+"-"+stage
        runCatching {
            File(context.filesDir,"$prefix.txt").writeText(
                compose.onRoot(useUnmergedTree=true).printToString(),Charsets.UTF_8)
        }.onFailure { android.util.Log.e("RegistryCandidate","Semantics capture failed",it) }
        runCatching {
            val bitmap=InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()
                ?: error("No emulator screenshot")
            try {
                File(context.filesDir,"$prefix.png").outputStream().use {
                    check(bitmap.compress(android.graphics.Bitmap.CompressFormat.PNG,100,it))
                }
            } finally { bitmap.recycle() }
        }.onFailure { android.util.Log.e("RegistryCandidate","Synthetic screenshot capture failed",it) }
    }

    private fun waitForNativeAction(label:String,diagnostic:()->String,assertion:()->Unit) {
        var lastAssertion = ""
        try {
            compose.waitUntil(15_000) {
                try {
                    assertion()
                    true
                } catch (failure: AssertionError) {
                    lastAssertion = failure.message.orEmpty()
                    false
                }
            }
        } catch (failure:Throwable) {
            if(failure !is ComposeTimeoutException && failure !is AssertionError) throw failure
            throw AssertionError(label+" native action not ready; "+diagnostic()+
                ", assertion="+lastAssertion, failure)
        }
    }

    @Test fun light320NativeHomeAndDynamicDiary() = render(false)
    @Test fun dark320NativeHomeAndDynamicDiary() = render(true)

    private fun render(dark:Boolean) = candidate { snapshot ->
        val v2=ThemeCompatibility.VISUAL_V2 in snapshot.manifest.requiredCapabilities
        val resolved=DtcgResolver().resolve(snapshot.globalJson,dark)
        val local=ThemeLayout.localColors(snapshot.homeJson,dark)
        val prepared=PreparedTheme(snapshot,resolved,
            ThemeLayout.check(snapshot.homeJson,LayoutScope.HOME,snapshot.assetDir,v2,local.keys),
            ThemeLayout.check(snapshot.dayHeaderJson?:BuiltInTheme.legacyDay(context),LayoutScope.DAY,snapshot.assetDir,v2&&snapshot.dayHeaderJson!=null,local.keys),
            ThemeLayout.check(snapshot.entryJson?:BuiltInTheme.legacyEntry(context),LayoutScope.ENTRY,snapshot.assetDir,v2&&snapshot.entryJson!=null,local.keys),
            HomeVisualStyle.parse(StrictJson.parse(snapshot.homeJson).asJsonObject,dark,resolvedHomeStyle(resolved).bindings(),snapshot.assetDir),
            local,dark)
        val dismissKeyboard=AtomicReference<(() -> Unit)?>(null)
        val failed=AtomicReference<String?>(null)
        val healthy=AtomicInteger()
        val session=ThemeSession(prepared,1,true,{true},{healthy.incrementAndGet()},{failed.set(it)})
        val vm=HomeViewModel(
            homeRepository=object:HomeRepository {
                override suspend fun saveRecord(content:String){saved.set(content)}
                override suspend fun getContentDates()=listOf(today,today.minusDays(1))
                override suspend fun getDailyDisplay(date:LocalDate)=DailyDisplay(date,
                    if(date==today) listOf(
                        RecordGroup("09:15",listOf(marker+" multilingual 中文\nsecond line"),RecordSource.REPORT),
                        RecordGroup("10:30",listOf("Pending fixture"),RecordSource.STAGING)
                    ) else listOf(RecordGroup("08:00",listOf("Historical fixture"),RecordSource.REPORT)))
            },
            connectionRepository=object:ConnectionRepository {
                override val isConnected=connected
                override suspend fun connectToMaster(url:String)=false
                override fun startPolling()=Unit
                override fun stopPolling()=Unit
            },
            pushRepository=object:PushRepository {
                override suspend fun push():PushResult { pushed.incrementAndGet();return PushResult.NoData }
                override suspend fun discardBatch(batchId:String)=Unit
            },
            dailyReportRepository=object:DailyReportRepository {
                override val cacheUsage=MutableStateFlow(0L)
                override suspend fun refreshCacheUsage()=Unit
                override suspend fun fetch(dates:List<LocalDate>)=FetchResult.Success
                override suspend fun fetchIndex(dates:List<LocalDate>)=FetchIndexResult.Success(emptyList())
                override suspend fun clear(dates:List<LocalDate>)=Unit
                override suspend fun clearBefore(cutoff:LocalDate)=Unit
                override suspend fun getReportStatus():Map<LocalDate,Int> = emptyMap()
            })
        compose.setContent {
            val focusManager=LocalFocusManager.current
            val keyboard=LocalSoftwareKeyboardController.current
            SideEffect { dismissKeyboard.set {
                focusManager.clearFocus(force=true)
                keyboard?.hide()
            } }
            MaterialTheme(colorScheme=resolved.colors,typography=resolved.typography,shapes=resolved.shapes){
                CompositionLocalProvider(LocalThemeSession provides session){
                    Box(Modifier.width(320.dp).fillMaxHeight()){
                        HomeScreen(rememberNavController(),vm,singleDateMode=prepared.home.week,
                            collapseTimeHeaders=true,visualStyle=prepared.visualStyle,
                            renderer={scope->
                                val admitted=rememberAdmittedTheme(session,true,{true})
                                if(admitted!=null)DynamicHome(scope,admitted,true,{true})
                            })
                    }
                }
            }
        }
        compose.waitUntil(30_000) { failed.get()!=null || (healthy.get()>0 &&
            compose.onAllNodesWithText(marker,substring=true,useUnmergedTree=true).fetchSemanticsNodes().isNotEmpty()) }
        assertNull("Actual renderer reported an error",failed.get())
        assertTrue("Required native slots did not reach render health",healthy.get()>0)
        compose.onNodeWithText(marker,substring=true,useUnmergedTree=true).assertIsDisplayed()
        compose.onNodeWithText("Pending fixture",substring=true,useUnmergedTree=true).assertIsDisplayed()
        compose.onNodeWithTag("home-action-scan").assertIsDisplayed()
        compose.onNodeWithTag("home-action-calendar").assertIsDisplayed()
        compose.onNodeWithTag("home-action-manage").assertIsDisplayed()
        compose.onNodeWithTag("home-compose-input").assertIsDisplayed().performTextInput("Registry input")
        compose.onNodeWithTag("home-record").assertIsDisplayed().assertIsEnabled().performClick()
        // The fake repository reports save before HomeViewModel commits the resulting
        // draft/input state. Wait for both, as the native host interaction test does.
        compose.waitUntil(10_000){saved.get()=="Registry input" && vm.uiState.value.inputText.isEmpty()}
        compose.waitForIdle()
        // A user finishes editing and dismisses the keyboard before using the
        // top toolbar. The isolated Compose test activity can pan the whole root
        // while the software IME is open (confirmed by negative topbar bounds).
        // Exercise real focus/IME dismissal, then require a visibly restored scan
        // control; do not skip the visible/interactive business-action assertions.
        compose.runOnIdle { requireNotNull(dismissKeyboard.get()).invoke() }
        waitForNativeAction("offline scan after keyboard dismissal", {
            "inputCleared="+vm.uiState.value.inputText.isEmpty()
        }) {
            compose.onNodeWithTag("home-action-scan").assertIsDisplayed().assertIsEnabled()
                .assertContentDescriptionEquals("扫码连接").assertHasClickAction()
        }
        captureUi(dark,"offline")
        compose.runOnIdle { connected.value=true }
        val stateDiagnostic = {
            "connected="+vm.uiState.value.isConnected+", pushing="+vm.uiState.value.isPushing+
                ", inputCleared="+vm.uiState.value.inputText.isEmpty()
        }
        try {
            // Independent Flow, re-scan and push checks; do not treat state change
            // alone as evidence of rendered, actionable native business controls.
            compose.waitUntil(15_000) { vm.uiState.value.isConnected }
            waitForNativeAction("scan",stateDiagnostic) {
                compose.onNodeWithTag("home-action-scan").assertIsDisplayed().assertIsEnabled()
                    .assertContentDescriptionEquals("重新扫码").assertHasClickAction()
            }
            waitForNativeAction("push",stateDiagnostic) {
                compose.onNodeWithTag("home-action-push").assertIsDisplayed().assertIsEnabled().assertHasClickAction()
            }
        } finally { captureUi(dark,"connected") }
        compose.onNodeWithTag("home-action-push").assertIsDisplayed().assertIsEnabled().assertHasClickAction().performClick()
        compose.waitUntil(10_000){pushed.get()>0}
        compose.waitForIdle()
        assertNull("Subsequent dynamic rendering failed",failed.get())
    }
}

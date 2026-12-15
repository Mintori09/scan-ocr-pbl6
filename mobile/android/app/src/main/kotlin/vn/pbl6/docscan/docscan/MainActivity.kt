package vn.pbl6.docscan.docscan

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.provider.DocumentsContract
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import java.io.File
import kotlin.concurrent.thread

class MainActivity : FlutterActivity() {
    private data class Pending(val source: File, val reply: MethodChannel.Result)

    private var pending: Pending? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL).setMethodCallHandler { call, result ->
            if (call.method != "saveCopy") {
                result.notImplemented()
            } else if (pending != null) {
                result.error("BUSY", "Export already running", null)
            } else {
                val args = call.arguments as? Map<*, *>
                chooseDestination(args?.get("path") as? String, args?.get("name") as? String, result)
            }
        }
    }

    private fun chooseDestination(path: String?, name: String?, reply: MethodChannel.Result) {
        try {
            require(!path.isNullOrBlank() && !name.isNullOrBlank())
            require(name == File(name).name && name.none { it == '\\' || it.isISOControl() })
            val file = File(path).canonicalFile
            val roots = listOf(File(applicationInfo.dataDir, "app_flutter"), cacheDir)
            require(roots.any { file.path.startsWith(it.canonicalPath + File.separator) })
            require(file.isFile && file.length() > 0 && file.extension == File(name).extension)
            val mime = requireNotNull(mimeTypes[file.extension])
            val picker = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE)
                type = mime
                putExtra(Intent.EXTRA_LOCAL_ONLY, true)
                putExtra(Intent.EXTRA_TITLE, name)
            }
            pending = Pending(file, reply)
            startActivityForResult(picker, CREATE_DOCUMENT)
        } catch (_: Exception) {
            pending = null
            reply.error("PICKER_FAILED", "Cannot select destination", null)
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode != CREATE_DOCUMENT) {
            super.onActivityResult(requestCode, resultCode, data)
            return
        }
        val request = pending ?: return
        val uri = data?.data
        when {
            resultCode == Activity.RESULT_CANCELED -> {
                pending = null
                request.reply.success(false)
            }
            resultCode != Activity.RESULT_OK || uri == null || uri.scheme != "content" -> {
                pending = null
                request.reply.error("PICKER_FAILED", "Invalid destination", null)
            }
            else -> writeCopy(request, uri)
        }
    }

    private fun writeCopy(request: Pending, destination: Uri) {
        thread(name = "docscan-export") {
            val copied = try {
                val size = request.source.length()
                require(size > 0)
                request.source.inputStream().use { input ->
                    checkNotNull(contentResolver.openOutputStream(destination, "w")).use { output ->
                        check(input.copyTo(output) == size)
                        output.flush()
                    }
                }
                true
            } catch (_: Exception) {
                // ACTION_CREATE_DOCUMENT allocated a new document. Discard a partial copy if supported.
                runCatching { DocumentsContract.deleteDocument(contentResolver, destination) }
                false
            }
            runOnUiThread {
                if (pending === request) {
                    pending = null
                    if (copied) request.reply.success(true)
                    else request.reply.error("WRITE_FAILED", "Could not finish copy", null)
                }
            }
        }
    }

    override fun cleanUpFlutterEngine(flutterEngine: FlutterEngine) {
        pending?.reply?.error("INTERRUPTED", "Export interrupted", null)
        pending = null
        super.cleanUpFlutterEngine(flutterEngine)
    }

    companion object {
        private const val CHANNEL = "vn.pbl6.docscan/export"
        private const val CREATE_DOCUMENT = 0x5C03
        private val mimeTypes = mapOf(
            "docx" to "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "md" to "text/markdown",
            "png" to "image/png",
            "jpg" to "image/jpeg",
            "pdf" to "application/pdf",
        )
    }
}

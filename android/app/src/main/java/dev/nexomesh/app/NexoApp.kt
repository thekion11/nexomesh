package dev.nexomesh.app

import android.app.Application
import dev.nexomesh.app.device.DeviceBridge
import dev.nexomesh.app.mesh.MeshNode
import dev.nexomesh.app.mesh.NodeStore
import dev.nexomesh.app.mesh.Settings

class NexoApp : Application() {
    lateinit var node: MeshNode; private set
    lateinit var device: DeviceBridge; private set

    override fun onCreate() {
        super.onCreate()
        device = DeviceBridge(this).also { it.createChannels() }
        node = MeshNode(NodeStore(this), device, Settings(this))
    }
}

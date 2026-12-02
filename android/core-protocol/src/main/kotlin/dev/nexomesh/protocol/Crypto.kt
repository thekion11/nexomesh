package dev.nexomesh.protocol

import org.bouncycastle.crypto.generators.SCrypt
import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import java.security.SecureRandom
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

class ProtocolException(msg: String) : Exception(msg)

object Crypto {
    val rng = SecureRandom()

    fun random(n: Int) = ByteArray(n).also { rng.nextBytes(it) }

    /** AES-256-GCM. Devuelve ciphertext||tag (formato de la librería `cryptography` de Python). */
    fun aesEncrypt(key: ByteArray, nonce: ByteArray, plain: ByteArray, aad: ByteArray?): ByteArray {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
        if (aad != null && aad.isNotEmpty()) c.updateAAD(aad)
        return c.doFinal(plain)
    }

    fun aesDecrypt(key: ByteArray, nonce: ByteArray, ct: ByteArray, aad: ByteArray?): ByteArray = try {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
        if (aad != null && aad.isNotEmpty()) c.updateAAD(aad)
        c.doFinal(ct)
    } catch (e: AEADBadTagException) {
        throw ProtocolException("autenticación AES-GCM fallida")
    }

    private fun hmac(key: ByteArray, data: ByteArray): ByteArray =
        Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(key, "HmacSHA256")) }.doFinal(data)

    /** HKDF-SHA256 con salt=None (32 ceros), como `cryptography` HKDF(salt=None). */
    fun hkdf(ikm: ByteArray, info: String, length: Int = 32): ByteArray {
        val prk = hmac(ByteArray(32), ikm)
        val out = java.io.ByteArrayOutputStream()
        var t = ByteArray(0); var i = 1
        while (out.size() < length) {
            t = hmac(prk, t + info.toByteArray() + byteArrayOf(i.toByte()))
            out.write(t); i++
        }
        return out.toByteArray().copyOf(length)
    }

    fun scrypt(secret: String, salt: ByteArray, n: Int = 1 shl 15, r: Int = 8, p: Int = 1): ByteArray =
        SCrypt.generate(secret.toByteArray(Charsets.UTF_8), salt, n, r, p, 32)

    fun verify(pub: ByteArray, sig: ByteArray, msg: ByteArray): Boolean = try {
        Ed25519Signer().run { init(false, Ed25519PublicKeyParameters(pub, 0)); update(msg, 0, msg.size); verifySignature(sig) }
    } catch (e: Exception) { false }

    fun nodeIdFromPub(pub: ByteArray): String = sha256Hex(pub).substring(0, 16)

    const val TRANSPORT_INFO = "nexomesh/transport/v1"
    const val MEDIA_INFO = "nexomesh/media-token/v1"
}

/** Identidad Ed25519 del nodo (semilla de 32 bytes). */
class Identity(val seed: ByteArray) {
    private val priv = Ed25519PrivateKeyParameters(seed, 0)
    val pub: ByteArray = priv.generatePublicKey().encoded
    val nodeId: String = Crypto.nodeIdFromPub(pub)

    fun sign(msg: ByteArray): ByteArray =
        Ed25519Signer().run { init(true, priv); update(msg, 0, msg.size); generateSignature() }

    companion object { fun generate() = Identity(Crypto.random(32)) }
}

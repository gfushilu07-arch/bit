// A streaming digest over a Git object (including its header), or plain SHA-256
// over the exact lock bytes. No compiler-owned cryptographic implementation.
#pragma once
#ifdef _WIN32
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <bcrypt.h>
#elif defined(__APPLE__)
#include <CommonCrypto/CommonDigest.h>
#else
#include <openssl/evp.h>
#endif

namespace goose {

class VendorHash {
    bool sha1;
#ifdef _WIN32
    BCRYPT_HASH_HANDLE handle = nullptr;
#elif defined(__APPLE__)
    CC_SHA1_CTX small;
    CC_SHA256_CTX large;
#else
    unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> handle { EVP_MD_CTX_new(), EVP_MD_CTX_free };
#endif
    [[noreturn]] static void Failed() { throw CompileError { "could not compute vendor digest" }; }
public:
    explicit VendorHash(bool short_id) : sha1(short_id) {
#ifdef _WIN32
        if (BCryptCreateHash(sha1 ? BCRYPT_SHA1_ALG_HANDLE : BCRYPT_SHA256_ALG_HANDLE,
                             &handle, nullptr, 0, nullptr, 0, 0) < 0) Failed();
#elif defined(__APPLE__)
        if (!(sha1 ? CC_SHA1_Init(&small) : CC_SHA256_Init(&large))) Failed();
#else
        if (!handle || !EVP_DigestInit_ex(handle.get(), sha1 ? EVP_sha1() : EVP_sha256(), nullptr)) Failed();
#endif
    }
    VendorHash(const VendorHash &) = delete;
    ~VendorHash() {
#ifdef _WIN32
        BCryptDestroyHash(handle);
#endif
    }
    void Update(string_view data) {
        while (!data.empty()) {
            auto size = (uint32_t)min<size_t>(data.size(), UINT32_MAX);
#ifdef _WIN32
            if (BCryptHashData(handle, (PUCHAR)data.data(), size, 0) < 0) Failed();
#elif defined(__APPLE__)
            if (!(sha1 ? CC_SHA1_Update(&small, data.data(), size) : CC_SHA256_Update(&large, data.data(), size))) Failed();
#else
            if (!EVP_DigestUpdate(handle.get(), data.data(), size)) Failed();
#endif
            data.remove_prefix(size);
        }
    }
    string Finish() {
        unsigned char bytes[32];
        unsigned n = sha1 ? 20 : 32;
#ifdef _WIN32
        if (BCryptFinishHash(handle, bytes, n, 0) < 0) Failed();
#elif defined(__APPLE__)
        if (!(sha1 ? CC_SHA1_Final(bytes, &small) : CC_SHA256_Final(bytes, &large))) Failed();
#else
        if (!EVP_DigestFinal_ex(handle.get(), bytes, &n)) Failed();
#endif
        return Hex({ (const char *)bytes, n });
    }
    static string Hex(string_view bytes) {
        constexpr char hex[] = "0123456789abcdef";
        string result;
        result.reserve(bytes.size() * 2);
        for (unsigned char c : bytes) {
            result += hex[c >> 4];
            result += hex[c & 15];
        }
        return result;
    }
};

}  // namespace goose

#include <iostream>
#include <chrono>
#include <iomanip>

struct Quat {
    float x, y, z, w;
};

struct Mat4 {
    float m[4][4];
};

// Nhan 2 Quaternion (cong thuc Hamilton thuan - 28 FLOPs)
inline Quat mul_quat(const Quat& a, const Quat& b) {
    return {
        a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y, // x
        a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x, // y
        a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w, // z
        a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z  // w
    };
}

// Cong 2 Quaternion (4 FLOPs)
inline Quat add_quat(const Quat& a, const Quat& b) {
    return {
        a.x + b.x,
        a.y + b.y,
        a.z + b.z,
        a.w + b.w
    };
}

// Nhan 2 ma tran 4x4 (64 mul + 48 add = 112 FLOPs)
inline Mat4 mul_mat4(const Mat4& a, const Mat4& b) {
    Mat4 r{};
    for (int i = 0; i < 4; ++i) {
        for (int j = 0; j < 4; ++j) {
            r.m[i][j] = a.m[i][0] * b.m[0][j]
                      + a.m[i][1] * b.m[1][j]
                      + a.m[i][2] * b.m[2][j]
                      + a.m[i][3] * b.m[3][j];
        }
    }
    return r;
}

template <typename T, typename Func>
void bench(const char* name, Func fn, T a, T b, T c, T d, long long iterations, double (*checksum)(const T&, const T&, const T&, const T&)) {
    // Warm-up
    for (int i = 0; i < 1'000'000; ++i) {
        a = fn(a, b);
    }

    auto start = std::chrono::high_resolution_clock::now();
    for (long long i = 0; i < iterations / 4; ++i) {
        a = fn(a, b);
        b = fn(b, c);
        c = fn(c, d);
        d = fn(d, a);
    }
    auto end = std::chrono::high_resolution_clock::now();

    double seconds = std::chrono::duration<double>(end - start).count();
    double mops = (iterations / seconds) / 1e6;

    std::cout << std::fixed << std::setprecision(2);
    std::cout << "[" << name << "] " << seconds << "s -> "
              << mops << " trieu phep/giay (check: "
              << checksum(a, b, c, d) << ")\n";
}

double check_quat(const Quat& a, const Quat& b, const Quat& c, const Quat& d) {
    return (a.x + b.x + c.x + d.x)
         + (a.y + b.y + c.y + d.y)
         + (a.z + b.z + c.z + d.z)
         + (a.w + b.w + c.w + d.w);
}

double check_mat4(const Mat4& a, const Mat4& b, const Mat4& c, const Mat4& d) {
    return a.m[0][0] + b.m[1][1] + c.m[2][2] + d.m[3][3];
}

int main() {
    const long long QUAT_ITERS = 400'000'000;
    const long long MAT4_ITERS = 100'000'000; // Giam 4 lan vi Mat4 nang gap ~4 lan

    Quat qa = {0.01f, 0.02f, 0.03f, 0.99f};
    Quat qb = {0.03f, 0.01f, 0.02f, 0.98f};
    Quat qc = {0.02f, 0.03f, 0.01f, 0.97f};
    Quat qd = {0.01f, 0.03f, 0.02f, 0.96f};

    Mat4 ma = {{{1.00f, 0.01f, 0.02f, 0.00f},
                {0.02f, 1.00f, 0.01f, 0.00f},
                {0.01f, 0.02f, 1.00f, 0.00f},
                {0.00f, 0.00f, 0.00f, 1.00f}}};
    Mat4 mb = ma, mc = ma, md = ma;
    mb.m[0][1] = 0.03f; mc.m[1][2] = 0.03f; md.m[2][0] = 0.03f;

    bench("Mul Quat ", mul_quat, qa, qb, qc, qd, QUAT_ITERS, check_quat);
    bench("Add Quat ", add_quat, qa, qb, qc, qd, QUAT_ITERS, check_quat);
    bench("Mul Mat4 ", mul_mat4, ma, mb, mc, md, MAT4_ITERS, check_mat4);

    return 0;
}

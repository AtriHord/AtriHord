"""Textures of the VR station background (web_files/js/vr/station_sky.webp, station_clouds.webp).
sky 1024x512: rows 0..351 the ground band (tileable in u), rows 352..511 the Milky-Way band (tileable in u).
clouds 512x512: tileable grey cloud density."""
import sys
import numpy as np
from PIL import Image

out = sys.argv[1]

def fractal(h, w, beta, seed, aspect=1.0):
    """Periodic fractal noise by spectral synthesis, normalised to 0..1 (roughly uniform via rank)."""
    r = np.random.default_rng(seed)
    fy = np.fft.fftfreq(h)[:, None] * h * aspect
    fx = np.fft.fftfreq(w)[None, :] * w
    f = np.sqrt(fx * fx + fy * fy); f[0, 0] = 1
    spec = (r.normal(size=(h, w)) + 1j * r.normal(size=(h, w))) / f ** (beta / 2)
    spec[0, 0] = 0
    n = np.real(np.fft.ifft2(spec))
    n = (n - n.mean()) / n.std()
    return n

def uniform(n):
    flat = n.ravel(); order = flat.argsort(); ranks = np.empty_like(order); ranks[order] = np.arange(flat.size)
    return (ranks / (flat.size - 1)).reshape(n.shape)

def smooth(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t)

def mix(a, b, t):
    return a + (b - a) * t[..., None]

# ---------------- ground band: 1024 x 352, the aspect makes the noise isotropic on the tile (1024 px = 128 deg, 352 px = 44 deg)
H, W = 352, 1024
asp = W / H
elev = uniform(fractal(H, W, 2.6, 11, asp))
fine = uniform(fractal(H, W, 1.8, 12, asp))
moist = uniform(fractal(H, W, 2.2, 13, asp))
sea = 0.6
land = smooth(sea - 0.004, sea + 0.004, elev + (fine - 0.5) * 0.03)
depth = np.clip((sea - elev) / sea, 0, 1)
ocean_deep = np.array([0.012, 0.045, 0.13]); ocean_mid = np.array([0.02, 0.09, 0.22]); shallow = np.array([0.07, 0.30, 0.38])
ocean = mix(np.broadcast_to(ocean_mid, (H, W, 3)), np.broadcast_to(ocean_deep, (H, W, 3)), smooth(0.05, 0.5, depth))
ocean = mix(ocean, np.broadcast_to(shallow, (H, W, 3)), (1 - smooth(0.0, 0.035, depth)) * 0.8)
ocean = ocean * (0.9 + 0.2 * fine[..., None])
hgt = np.clip((elev - sea) / (1 - sea), 0, 1)
forest = np.array([0.05, 0.12, 0.035]); grass = np.array([0.16, 0.20, 0.07]); desert = np.array([0.50, 0.38, 0.22]); rock = np.array([0.26, 0.21, 0.17]); snow = np.array([0.85, 0.87, 0.9])
c = mix(np.broadcast_to(desert, (H, W, 3)), np.broadcast_to(grass, (H, W, 3)), smooth(0.35, 0.6, moist))
c = mix(c, np.broadcast_to(forest, (H, W, 3)), smooth(0.6, 0.85, moist))
c = mix(c, np.broadcast_to(rock, (H, W, 3)), smooth(0.45, 0.75, hgt + (fine - 0.5) * 0.3))
c = mix(c, np.broadcast_to(snow, (H, W, 3)), smooth(0.93, 1.03, hgt + (fine - 0.5) * 0.2))
c = c * (0.75 + 0.5 * fine[..., None])
ground = mix(ocean, c, land)

# ---------------- Milky Way band: 1024 x 160 (360 x 56 deg)
H2 = 160
r = np.random.default_rng(21)
v = (np.arange(H2) - H2 / 2 + 0.5)[:, None] / (H2 / 2)          # -1..1 across the band
u = np.arange(W)[None, :] / W
core = np.exp(-((((u - 0.5 + 0.5) % 1) - 0.5) ** 2) / (2 * 0.085 ** 2))  # galactic centre at u = 0.5
width = 0.20 + 0.16 * core
glow = np.exp(-(v ** 2) / (2 * width ** 2)) * (0.32 + 0.68 * core)
bulge = np.exp(-((v / 0.42) ** 2 + (((u - 0.5)) / 0.07) ** 2)) * 0.5
n1 = uniform(fractal(H2, W, 2.4, 22, W / H2 / (360 / 56)))
n2 = uniform(fractal(H2, W, 1.6, 23, W / H2 / (360 / 56)))
dust_line = np.exp(-((v - 0.05 + (n1 - 0.5) * 0.35) ** 2) / (2 * 0.07 ** 2))
dust = np.clip(dust_line * (0.55 + 0.9 * n2) * smooth(0.05, 0.5, glow), 0, 0.92)
cloudy = glow * (0.55 + 0.9 * n1 * n2 * 2) + bulge
lum = cloudy * (1 - dust)
edge = smooth(1.0, 0.72, np.abs(v))                              # fade to black before the band's edge
lum = (lum ** 1.5) * edge
warm = np.array([1.0, 0.80, 0.58]); cool = np.array([0.62, 0.74, 1.0])
tint = mix(np.broadcast_to(cool, (H2, W, 3)), np.broadcast_to(warm, (H2, W, 3)), np.clip(core * 1.1 + bulge, 0, 1) * np.ones((H2, 1)))
mw = tint * lum[..., None] * 0.2
# unresolved star dust: many faint specks, denser in the band
dens = (glow * 0.9 + 0.04) * edge
specks = (r.random((H2, W)) < dens * 0.07) * r.random((H2, W)) ** 2 * 0.4
mw = mw + specks[..., None] * mix(np.broadcast_to(cool, (H2, W, 3)), np.broadcast_to(np.array([1.0, 0.95, 0.85]), (H2, W, 3)), r.random((H2, W)))
mw = np.clip(mw, 0, 1)

def srgb(x):
    x = np.clip(x, 0, 1)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)

sky = np.zeros((512, W, 3))
sky[:352] = srgb(ground)
sky[352:] = srgb(mw)
Image.fromarray((sky * 255 + 0.5).astype(np.uint8)).save(out + "/station_sky.webp", quality=82, method=6)
Image.fromarray((sky * 255 + 0.5).astype(np.uint8)).save("sky_preview.png")

# ---------------- clouds: 512 x 512 tileable density
S = 512
a = fractal(S, S, 2.5, 31); b = fractal(S, S, 1.9, 32); w1 = fractal(S, S, 3.0, 33)
yy, xx = np.mgrid[0:S, 0:S]
# a little swirl: sample a through a smooth displacement
dx = (np.roll(w1, 37, 1) * 14).astype(int); dy = (w1 * 14).astype(int)
aw = a[(yy + dy) % S, (xx + dx) % S]
d = uniform(aw * 0.7 + b * 0.3)
Image.fromarray((d * 255 + 0.5).astype(np.uint8), "L").save(out + "/station_clouds.webp", quality=80, method=6)
Image.fromarray((d * 255 + 0.5).astype(np.uint8), "L").save("clouds_preview.png")

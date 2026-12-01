"""
TAUT-lite residual v3.1: bloques y red completa.

U-Net de 2 niveles. El encoder conserva las 5 horas; el tiempo se colapsa con una
fusión residual centrada en 3 puntos; el decoder es 2D. La salida es la corrección
z = (Y - G) / C sobre el GFS(t) interpolado.

Formas: (B, C, T, H, W) en el encoder. Las capas de atención trabajan en
channels-last y "por frame": (B·T, H, W, C).
"""
import math

import torch
import torch.nn as nn
import torch.nn.functional as F

from .data import (CROP_COLS, CROP_ROWS, HALO_SHAPE, N_FRAMES, N_HISTORY, N_RUN_CHANNELS, N_RUN_MEMORY,
                   N_STABILITY, N_STABILITY_CHANNELS, N_STATE, N_SX, N_VALLEY, relative_humidity)
from .metric import C as RESIDUAL_SCALE

IN_CHANNELS = 16
STAGE_CHANNELS = (32, 64, 128)
HEAD_DIM = 16                       # número de cabezas = canales / 16


# --------------------------------------------------------------------------- piezas básicas
class LayerNormC(nn.Module):
    """
    LayerNorm sobre canales, posición por posición, para tensores channels-first.
    No mezcla píxeles ni muestras, a diferencia de BatchNorm o GroupNorm.
    """

    def __init__(self, channels):
        super().__init__()
        self.norm = nn.LayerNorm(channels)

    def forward(self, x):
        return self.norm(x.movedim(1, -1)).movedim(-1, 1)


class Block2Plus1D(nn.Module):
    """Residual: primero mezcla en el tiempo (3,1,1) y después en el espacio (1,3,3)."""

    def __init__(self, channels):
        super().__init__()
        self.norm1 = LayerNormC(channels)
        self.temporal = nn.Conv3d(channels, channels, kernel_size=(3, 1, 1))
        self.norm2 = LayerNormC(channels)
        self.spatial = nn.Conv3d(channels, channels, kernel_size=(1, 3, 3), padding=(0, 1, 1))

    def forward(self, x):                                       # (B, C, 5, H, W)
        h = self.norm1(x)
        # Réplica temporal: en los extremos de la ventana no se inventan frames en cero.
        h = F.pad(h, (0, 0, 0, 0, 1, 1), mode="replicate")
        h = F.gelu(self.temporal(h))
        h = self.spatial(self.norm2(h))
        return x + h


# --------------------------------------------------------------------------- atención
def window_partition(x, window):
    """(B, H, W, C) -> (B·nW, Mh·Mw, C)."""
    B, H, W, C = x.shape
    mh, mw = window
    x = x.reshape(B, H // mh, mh, W // mw, mw, C).permute(0, 1, 3, 2, 4, 5)
    return x.reshape(-1, mh * mw, C)


def window_reverse(windows, window, H, W):
    """(B·nW, Mh·Mw, C) -> (B, H, W, C)."""
    mh, mw = window
    C = windows.shape[-1]
    x = windows.reshape(-1, H // mh, W // mw, mh, mw, C).permute(0, 1, 3, 2, 4, 5)
    return x.reshape(-1, H, W, C)


def relative_position_index(window):
    """Para cada par de tokens de la ventana, qué fila de la tabla de bias le toca."""
    mh, mw = window
    coords = torch.stack(torch.meshgrid(torch.arange(mh), torch.arange(mw), indexing="ij")).flatten(1)
    relative = coords[:, :, None] - coords[:, None, :]           # (2, N, N)
    return (relative[0] + mh - 1) * (2 * mw - 1) + (relative[1] + mw - 1)


def shifted_window_mask(resolution, window, shift):
    """
    (nW, N, N) con 0 donde se permite atender y -100 donde no.

    Tras el cyclic shift, una ventana puede juntar píxeles de bordes opuestos del mapa
    que nunca fueron vecinos. Se numeran las regiones y solo se atiende dentro de la misma.
    """
    H, W = resolution
    (mh, mw), (sh, sw) = window, shift
    regions = torch.zeros(1, H, W, 1)
    label = 0
    for rows in (slice(0, -mh), slice(-mh, -sh), slice(-sh, None)):
        for cols in (slice(0, -mw), slice(-mw, -sw), slice(-sw, None)):
            regions[:, rows, cols, :] = label
            label += 1
    ids = window_partition(regions, window).squeeze(-1)           # (nW, N)
    different = ids[:, None, :] != ids[:, :, None]
    return torch.zeros(different.shape).masked_fill(different, -100.0)


class WindowAttention(nn.Module):
    """Atención multi-cabeza dentro de una ventana, con relative position bias."""

    def __init__(self, channels, window, heads):
        super().__init__()
        assert channels % heads == 0
        mh, mw = window
        self.heads = heads
        self.scale = (channels // heads) ** -0.5
        self.qkv = nn.Linear(channels, 3 * channels)
        self.proj = nn.Linear(channels, channels)
        self.rel_bias_table = nn.Parameter(torch.zeros((2 * mh - 1) * (2 * mw - 1), heads))
        nn.init.trunc_normal_(self.rel_bias_table, std=0.02)
        # persistent=False: se reconstruye solo, no infla el state_dict.
        self.register_buffer("rel_index", relative_position_index(window), persistent=False)

    def forward(self, x, mask=None):                              # (B·nW, N, C)
        B, N, C = x.shape
        qkv = self.qkv(x).reshape(B, N, 3, self.heads, C // self.heads).permute(2, 0, 3, 1, 4)
        q, k, v = qkv.unbind(0)                                   # (B, heads, N, d)

        attn = (q * self.scale) @ k.transpose(-2, -1)             # (B, heads, N, N)
        attn = attn + self.rel_bias_table[self.rel_index].permute(2, 0, 1)
        if mask is not None:
            n_windows = mask.shape[0]
            attn = attn.reshape(B // n_windows, n_windows, self.heads, N, N) + mask[None, :, None]
            attn = attn.reshape(B, self.heads, N, N)

        # Softmax en fp32: en fp16 las exponenciales pierden precisión o desbordan.
        attn = attn.float().softmax(dim=-1)
        out = (attn.to(v.dtype) @ v).transpose(1, 2).reshape(B, N, C)
        return self.proj(out)


def drop_path(branch, rate, frames, training):
    """
    Stochastic depth: apaga la rama residual completa de algunas MUESTRAS (los 5
    frames de una muestra juntos) y reescala el resto. Solo actúa al entrenar.
    """
    if rate == 0.0 or not training:
        return branch                       # sin consumir números aleatorios
    samples = branch.shape[0] // frames
    keep = (torch.rand(samples, device=branch.device) >= rate).repeat_interleave(frames)
    return branch * keep.view(-1, *([1] * (branch.dim() - 1))).to(branch.dtype) / (1.0 - rate)


class TransformerBlock(nn.Module):
    """
    LN -> atención por ventanas -> +x -> LN -> MLP -> +x, sobre (B', H, W, C).

    shift=(0,0) da W-MSA; shift=(M/2,M/2) da SW-MSA. Con window == resolution y sin
    shift es la atención global del bottleneck (una sola ventana con todo el frame).
    """

    def __init__(self, channels, resolution, window, shift, heads, drop_rate=0.0):
        super().__init__()
        assert resolution[0] % window[0] == 0 and resolution[1] % window[1] == 0
        self.window, self.shift = window, shift
        self.drop_rate = drop_rate
        self.norm1 = nn.LayerNorm(channels)
        self.attn = WindowAttention(channels, window, heads)
        self.norm2 = nn.LayerNorm(channels)
        self.mlp = nn.Sequential(nn.Linear(channels, 4 * channels), nn.GELU(),
                                 nn.Linear(4 * channels, channels))
        mask = shifted_window_mask(resolution, window, shift) if any(shift) else None
        self.register_buffer("attn_mask", mask, persistent=False)

    def forward(self, x, frames=1):
        H, W = x.shape[1:3]
        sh, sw = self.shift
        h = self.norm1(x)
        if any(self.shift):
            h = torch.roll(h, shifts=(-sh, -sw), dims=(1, 2))
        h = self.attn(window_partition(h, self.window), self.attn_mask)
        h = window_reverse(h, self.window, H, W)
        if any(self.shift):
            h = torch.roll(h, shifts=(sh, sw), dims=(1, 2))
        x = x + drop_path(h, self.drop_rate, frames, self.training)
        return x + drop_path(self.mlp(self.norm2(x)), self.drop_rate, frames, self.training)


class PerFrameAttention(nn.Module):
    """
    Cadena de TransformerBlock aplicada a cada frame por separado, con pesos
    compartidos. Acepta (B, C, H, W) o (B, C, T, H, W). No hay atención entre tiempos:
    eso ya lo hacen las convoluciones temporales y las fusiones.
    """

    def __init__(self, channels, resolution, window, shifts, head_dim=HEAD_DIM, drop_rates=(0.0, 0.0)):
        super().__init__()
        assert channels % head_dim == 0, f"{channels} canales no son divisibles entre {head_dim}"
        heads = channels // head_dim
        self.blocks = nn.ModuleList(
            [TransformerBlock(channels, resolution, window, shift, heads, rate)
             for shift, rate in zip(shifts, drop_rates)])

    def forward(self, x):
        is_video = x.dim() == 5
        if is_video:
            B, C, T, H, W = x.shape
            h = x.permute(0, 2, 3, 4, 1).reshape(B * T, H, W, C)
        else:
            h = x.permute(0, 2, 3, 1)
        for block in self.blocks:
            h = block(h, frames=T if is_video else 1)
        if is_video:
            return h.reshape(B, T, H, W, C).permute(0, 4, 1, 2, 3)
        return h.permute(0, 3, 1, 2)


def swin_pair(channels, resolution, window_size, head_dim=HEAD_DIM, drop_rates=(0.0, 0.0)):
    """Par W-MSA + SW-MSA (shift M/2)."""
    half = window_size // 2
    return PerFrameAttention(channels, resolution, (window_size, window_size), [(0, 0), (half, half)],
                             head_dim, drop_rates)


class ConvBlock(nn.Module):
    """
    Ablación E2: en lugar de CADA par Swin, UN bloque residual por frame
    LN -> conv 3×3 -> GELU -> conv 3×3 -> +x, con los mismos canales.
    """

    def __init__(self, channels, drop_rate=0.0):
        super().__init__()
        self.drop_rate = drop_rate
        self.block = nn.Sequential(LayerNormC(channels), nn.Conv2d(channels, channels, 3, padding=1),
                                   nn.GELU(), nn.Conv2d(channels, channels, 3, padding=1))

    def forward(self, x):
        is_video = x.dim() == 5
        frames = 1
        if is_video:
            B, C, T, H, W = x.shape
            frames = T
            x = x.permute(0, 2, 1, 3, 4).reshape(B * T, C, H, W)
        x = x + drop_path(self.block(x), self.drop_rate, frames, self.training)
        if is_video:
            return x.reshape(B, T, C, H, W).permute(0, 2, 1, 3, 4)
        return x


def local_pair(channels, resolution, window_size, head_dim, drop_rates, conv_blocks):
    """Mezcla espacial local: par Swin (base) o un bloque convolucional (ablación E2)."""
    if conv_blocks:
        # Un bloque ocupa el lugar de dos: usa el drop path promedio del par.
        return ConvBlock(channels, sum(drop_rates) / len(drop_rates))
    return swin_pair(channels, resolution, window_size, head_dim, drop_rates)


# --------------------------------------------------------------------------- etapas
class TemporalFusion(nn.Module):
    """
    S = frame central + Conv3d(5,1,1) de los 5 frames.

    La conv empieza en cero y sin bias: al inicio S es exactamente el frame t y la red
    aprende de a poco cuánto aportan las horas vecinas.
    """

    def __init__(self, channels):
        super().__init__()
        self.conv = nn.Conv3d(channels, channels, kernel_size=(N_FRAMES, 1, 1), bias=False)

    def forward(self, E):                                         # (B, C, 5, H, W)
        return E[:, :, N_FRAMES // 2] + self.conv(E).squeeze(2)   # (B, C, H, W)


class Down(nn.Module):
    """Conv (1,3,3) + LN. Con stride 2 reduce el espacio a la mitad sin tocar el tiempo."""

    def __init__(self, in_channels, out_channels, stride):
        super().__init__()
        self.conv = nn.Conv3d(in_channels, out_channels, kernel_size=(1, 3, 3),
                              stride=(1, stride, stride), padding=(0, 1, 1))
        self.norm = LayerNormC(out_channels)

    def forward(self, x):
        return self.norm(self.conv(x))


class DecoderStage(nn.Module):
    """Upsample bilineal ×2 -> 1×1 -> concat con el skip -> LN -> 3×3 -> GELU -> par Swin."""

    def __init__(self, in_channels, out_channels, resolution, window_size, head_dim=HEAD_DIM,
                 drop_rates=(0.0, 0.0), conv_blocks=False):
        super().__init__()
        self.reduce = nn.Conv2d(in_channels, out_channels, kernel_size=1)
        self.norm = LayerNormC(2 * out_channels)
        self.mix = nn.Conv2d(2 * out_channels, out_channels, kernel_size=3, padding=1)
        self.swin = local_pair(out_channels, resolution, window_size, head_dim, drop_rates, conv_blocks)

    def forward(self, x, skip):
        # Bilineal y no convolución transpuesta: evita artefactos de tablero.
        x = F.interpolate(x, scale_factor=2, mode="bilinear", align_corners=False)
        x = torch.cat([self.reduce(x), skip], dim=1)
        x = F.gelu(self.mix(self.norm(x)))
        return self.swin(x)


class Head(nn.Module):
    """La última conv empieza en cero: la red arranca prediciendo exactamente G."""

    def __init__(self, channels, out_channels=4):
        super().__init__()
        self.norm = LayerNormC(channels)
        self.conv = nn.Conv2d(channels, channels, kernel_size=3, padding=1)
        self.out = nn.Conv2d(channels, out_channels, kernel_size=1)

    def forward(self, x):
        return self.out(F.gelu(self.conv(self.norm(x))))


# --------------------------------------------------------------------------- red completa
class TAUTLite(nn.Module):
    """
    Entrada (B, 16, 5, 72, 40); salida z (B, 4, 70, 35).

    Los valores por defecto son la arquitectura base v3.1. Los argumentos solo sirven
    para las pruebas acordadas: drop path, ablación E2 (conv_blocks) y otros canales.
    """

    def __init__(self, channels=STAGE_CHANNELS, head_dim=HEAD_DIM, drop_path_rate=0.0, conv_blocks=False,
                 in_channels=IN_CHANNELS):          # 20 si entra la climatología del WRF (paso 2b)
        super().__init__()
        self.in_channels = in_channels
        self.uses_climatology, self.uses_orography, self.base = in_channels == 20, False, "gfs"
        self.uses_context = self.uses_history = self.uses_run = self.uses_lead = self.uses_coarse = False
        self.uses_sun, self.uses_valley, self.uses_sx, self.uses_stability = 0, False, False, False
        self.uses_ridge_input = self.uses_state = False
        c1, c2, c3 = channels
        # Drop path lineal de 0 a drop_path_rate sobre los 10 bloques, en orden de forward.
        rates = torch.linspace(0, drop_path_rate, 10).tolist()
        pairs = [rates[i:i + 2] for i in range(0, 10, 2)]     # etapa1, etapa2, bottleneck, dec2, dec1
        H, W = HALO_SHAPE
        res1, res2, res3 = (H, W), (H // 2, W // 2), (H // 4, W // 4)

        self.stem = Down(in_channels, c1, stride=1)
        self.stage1 = nn.Sequential(Block2Plus1D(c1),
                                    local_pair(c1, res1, 8, head_dim, pairs[0], conv_blocks))
        self.fuse1 = TemporalFusion(c1)
        self.down1 = Down(c1, c2, stride=2)
        self.stage2 = nn.Sequential(Block2Plus1D(c2),
                                    local_pair(c2, res2, 4, head_dim, pairs[1], conv_blocks))
        self.fuse2 = TemporalFusion(c2)
        self.down2 = Down(c2, c3, stride=2)
        # Atención global: una ventana del tamaño del frame (18×10 = 180 tokens), sin shift.
        # En E2 la atención global se conserva: solo se reemplazan los pares Swin.
        self.bottleneck = nn.Sequential(
            Block2Plus1D(c3), PerFrameAttention(c3, res3, res3, [(0, 0), (0, 0)], head_dim, pairs[2]))
        self.fuse3 = TemporalFusion(c3)
        self.decoder2 = DecoderStage(c3, c2, res2, 4, head_dim, pairs[3], conv_blocks)
        self.decoder1 = DecoderStage(c2, c1, res1, 8, head_dim, pairs[4], conv_blocks)
        self.head = Head(c1)

        self.register_buffer("C", torch.tensor(RESIDUAL_SCALE, dtype=torch.float32).view(1, 4, 1, 1),
                             persistent=False)
        self._init_weights()

    def _init_weights(self):
        # Lineales con trunc_normal; las convs quedan con el default de PyTorch,
        # salvo las que la especificación pide en cero.
        for module in self.modules():
            if isinstance(module, nn.Linear):
                nn.init.trunc_normal_(module.weight, std=0.02)
                nn.init.zeros_(module.bias)
        for fusion in (self.fuse1, self.fuse2, self.fuse3):
            nn.init.zeros_(fusion.conv.weight)
        nn.init.zeros_(self.head.out.weight)
        nn.init.zeros_(self.head.out.bias)

    def forward(self, x):
        assert x.shape[1:] == (self.in_channels, N_FRAMES, *HALO_SHAPE), x.shape
        e1 = self.stage1(self.stem(x))                            # (B, 32, 5, 72, 40)
        s1 = self.fuse1(e1)                                       # (B, 32, 72, 40)
        e2 = self.stage2(self.down1(e1))                          # (B, 64, 5, 36, 20)
        s2 = self.fuse2(e2)                                       # (B, 64, 36, 20)
        e3 = self.bottleneck(self.down2(e2))                      # (B, 128, 5, 18, 10)
        b = self.fuse3(e3)                                        # (B, 128, 18, 10)
        f2 = self.decoder2(b, s2)                                 # (B, 64, 36, 20)
        f3 = self.decoder1(f2, s1)                                # (B, 32, 72, 40)
        out = self.head(f3)                                       # (B, 4, 72, 40)
        return out[:, :, CROP_ROWS, CROP_COLS]                    # el halo no entra a la loss

    def reconstruct(self, z, G):
        """Ŷ = G + C·z, en unidades físicas (B, 4, 70, 35)."""
        return G + self.C * z.float()


# --------------------------------------------------------------------------- Lite U-Net (paso 6)
class ResBlock2D(nn.Module):
    """x + conv 3×3(GELU(conv 3×3(LN(x))))."""

    def __init__(self, channels, drop_rate=0.0, dropout=0.0):
        super().__init__()
        self.drop_rate, self.dropout = drop_rate, dropout
        self.block = nn.Sequential(LayerNormC(channels), nn.Conv2d(channels, channels, 3, padding=1),
                                   nn.GELU(), nn.Conv2d(channels, channels, 3, padding=1))

    def forward(self, x, film=None):
        h = self.block[0](x)
        if film is not None:                          # E9: LN(x)·(1+γ)+β antes del GELU
            h = modulate(h, film)
        h = x + drop_path(self.block[1:](h), self.drop_rate, 1, self.training)
        if self.dropout:                              # E11: Dropout2d tras cada bloque residual
            h = F.dropout2d(h, self.dropout, self.training)
        return h


class ConvNeXtBlock(nn.Module):
    """A2: x + MLP 1×1 (expansión 4)(LN(conv depthwise 7×7(x))). Misma interfaz que ResBlock2D."""

    def __init__(self, channels, drop_rate=0.0, dropout=0.0):
        super().__init__()
        self.drop_rate, self.dropout = drop_rate, dropout
        self.depthwise = nn.Conv2d(channels, channels, 7, padding=3, groups=channels)
        self.norm = LayerNormC(channels)
        self.mlp = nn.Sequential(nn.Conv2d(channels, 4 * channels, 1), nn.GELU(),
                                 nn.Conv2d(4 * channels, channels, 1))

    def forward(self, x, film=None):
        h = self.norm(self.depthwise(x))
        if film is not None:
            h = modulate(h, film)
        h = x + drop_path(self.mlp(h), self.drop_rate, 1, self.training)
        if self.dropout:
            h = F.dropout2d(h, self.dropout, self.training)
        return h


class BottleneckAttention(nn.Module):
    """
    A1: self-attention global multi-cabeza sobre los tokens del cuello (18×10 = 180), con posición
    aprendida: x + proj(atención(LN(tokens + posición))). La proyección de salida empieza en cero:
    al inicio la red es exactamente la misma sin atención.
    """

    def __init__(self, channels, resolution, heads=4):
        super().__init__()
        assert channels % heads == 0
        self.heads, self.scale = heads, (channels // heads) ** -0.5
        self.resolution = tuple(resolution)
        self.pos = nn.Parameter(torch.zeros(1, resolution[0] * resolution[1], channels))
        self.norm = nn.LayerNorm(channels)
        self.qkv = nn.Linear(channels, 3 * channels)
        self.proj = nn.Linear(channels, channels)
        nn.init.trunc_normal_(self.pos, std=0.02)
        nn.init.zeros_(self.proj.weight)
        nn.init.zeros_(self.proj.bias)

    def forward(self, x):                                           # (B, C, h, w)
        B, C, H, W = x.shape
        assert (H, W) == self.resolution, x.shape
        tokens = x.flatten(2).transpose(1, 2)                       # (B, N, C)
        h = self.norm(tokens + self.pos)
        q, k, v = self.qkv(h).reshape(B, H * W, 3, self.heads, C // self.heads).permute(2, 0, 3, 1, 4).unbind(0)
        attention = ((q * self.scale) @ k.transpose(-2, -1)).float().softmax(dim=-1)
        h = (attention.to(v.dtype) @ v).transpose(1, 2).reshape(B, H * W, C)
        return (tokens + self.proj(h)).transpose(1, 2).reshape(B, C, H, W)


class Decoder(nn.Module):
    """A3: un decodificador completo de la Lite U-Net (dos niveles y cabeza) para algunas variables."""

    def __init__(self, channels, blocks, out_channels):
        super().__init__()
        c1, c2, c3 = channels
        self.up2 = nn.Conv2d(c3, c2, 1)
        self.merge2 = nn.Conv2d(2 * c2, c2, 1)
        self.decoder2 = blocks(c2, 2)
        self.up1 = nn.Conv2d(c2, c1, 1)
        self.merge1 = nn.Conv2d(2 * c1, c1, 1)
        self.decoder1 = blocks(c1, 2)
        self.head = Head(c1, out_channels)
        nn.init.zeros_(self.head.out.weight)
        nn.init.zeros_(self.head.out.bias)

    def forward(self, h, s2, s1):
        h = self.up2(F.interpolate(h, scale_factor=2, mode="bilinear", align_corners=False))
        h = run_blocks(self.decoder2, self.merge2(torch.cat([h, s2], dim=1)))
        h = self.up1(F.interpolate(h, scale_factor=2, mode="bilinear", align_corners=False))
        h = run_blocks(self.decoder1, self.merge1(torch.cat([h, s1], dim=1)))
        return self.head(h)


SPLIT_OUTPUTS = (1, 1, 2)           # A3: (RH), (T), (U, V), en el orden de las salidas


def modulate(h, film):
    """FiLM con γ y β de forma (B, canales)."""
    gamma, beta = film
    return h * (1 + gamma[:, :, None, None]) + beta[:, :, None, None]


def run_blocks(blocks, h, film=None):
    for block in blocks:
        h = block(h, film)
    return h


def crop_patches(maps, offsets, size):
    """maps (B, C, H, W) -> (B, C, h, w): un recorte distinto por muestra. offsets (B, 2)."""
    batch = torch.arange(len(maps), device=maps.device)
    rows = offsets[:, 0, None] + torch.arange(size[0], device=maps.device)
    cols = offsets[:, 1, None] + torch.arange(size[1], device=maps.device)
    return maps[batch[:, None, None], :, rows[:, :, None], cols[:, None, :]].permute(0, 3, 1, 2).contiguous()


class TimeFiLM(nn.Module):
    """
    E9: γ y β por etapa a partir de la hora. c = [sin, cos de la hora local, lead/23,
    sin, cos de 2π·lead/24], con lead = horas desde las 00 UTC. La última lineal empieza
    en cero: al inicio no cambia nada.
    """

    def __init__(self, widths, n_extra=0):
        super().__init__()
        self.widths = widths                            # {etapa: canales}
        # n_extra: índices de estabilidad (E25) que acompañan a la hora.
        self.net = nn.Sequential(nn.Linear(5 + n_extra, 32), nn.GELU(), nn.Linear(32, 2 * sum(widths.values())))
        nn.init.zeros_(self.net[2].weight)
        nn.init.zeros_(self.net[2].bias)

    @staticmethod
    def time_vector(hour):
        """hour (B, 2) = sen y cos de la hora local de t, tal como vienen en la entrada."""
        local = torch.round(torch.atan2(hour[:, 0], hour[:, 1]) * 24 / (2 * math.pi)) % 24
        lead = (local + 5) % 24                         # hora UTC = horas desde las 00 UTC
        angle = 2 * math.pi * lead / 24
        return torch.stack([hour[:, 0], hour[:, 1], lead / 23, torch.sin(angle), torch.cos(angle)], dim=1)

    def forward(self, hour, extra=None):
        vector = self.time_vector(hour.float())
        if extra is not None:
            vector = torch.cat([vector, extra.float()], dim=1)
        values = self.net(vector)
        film, start = {}, 0
        for name, width in self.widths.items():
            film[name] = (values[:, start:start + width], values[:, start + width:start + 2 * width])
            start += 2 * width
        return film


def _conv_norm(in_channels, out_channels, stride):
    return nn.Sequential(nn.Conv2d(in_channels, out_channels, 3, stride=stride, padding=1),
                         LayerNormC(out_channels))


class GFSContext(nn.Module):
    """
    E5: resume el GFS completo (17×13, 5 frames × 4 variables) en γ y β para modular el
    bottleneck (FiLM). La grilla fina solo ve su recorte; esto le da el entorno grande.
    La lineal final empieza en cero: al inicio FiLM es la identidad.
    """

    def __init__(self, out_channels):
        super().__init__()
        self.encoder = nn.Sequential(
            _conv_norm(4 * N_FRAMES, 32, stride=1), nn.GELU(),      # 17×13
            _conv_norm(32, 64, stride=2), nn.GELU(),                # 9×7
            _conv_norm(64, 64, stride=2), nn.GELU())                # 5×4
        self.film = nn.Linear(64, 2 * out_channels)
        nn.init.zeros_(self.film.weight)
        nn.init.zeros_(self.film.bias)

    def forward(self, context):                                     # (B, 20, 17, 13)
        gamma, beta = self.film(self.encoder(context).mean(dim=(2, 3))).chunk(2, dim=1)
        return gamma[:, :, None, None], beta[:, :, None, None]


class CoarseBranch(nn.Module):
    """
    E8: procesa el GFS completo en su grilla gruesa (17×13) y lleva sus features a la grilla
    ampliada con la MISMA interpolación bilineal por coordenadas que usa el GFS.
    Entrada: 20 canales (5 frames × RH,T,U,V) + sen/cos de la hora local de t.
    """

    def __init__(self, channels=64, dropout=0.0):
        super().__init__()
        self.stem = nn.Sequential(nn.Conv2d(4 * N_FRAMES + 2, channels, 3, padding=1), nn.GELU())
        self.blocks = nn.Sequential(ResBlock2D(channels, dropout=dropout), ResBlock2D(channels, dropout=dropout))

    def forward(self, gfs, hour, interp, film=None):
        """Devuelve (features en la grilla ampliada 72×40, features en la grilla GFS 17×13)."""
        # gfs (B,20,17,13) con fila 0 = sur; hour (B,2); interp (72*40, 17*13).
        maps = hour[:, :, None, None].expand(-1, -1, *gfs.shape[2:])
        features = run_blocks(self.blocks, self.stem(torch.cat([gfs, maps], dim=1)), film)
        fine = features.flatten(2) @ interp.T.to(features.dtype)                # (B, C, 72*40)
        return fine.reshape(*features.shape[:2], *HALO_SHAPE), features


class LiteUNet(nn.Module):
    """
    Ablación ligera, solo 2D. Los 5 frames se apilan como canales: 5 × 8 dinámicos
    + 8 estáticos = 48. Sin (2+1)D, Swin, atención ni fusiones temporales.

    Misma interfaz que TAUTLite: entrada (B, 16, 5, 72, 40), salida z (B, 4, 70, 35).
    """

    def __init__(self, channels=STAGE_CHANNELS, bottleneck_blocks=2, drop_path_rate=0.0,
                 in_channels=IN_CHANNELS,           # 16, +4 con climatología, +2 con rasgos de relieve
                 orography=False, frames=N_FRAMES, base="gfs", context=False, history=False,
                 run_memory=False, lead=False, coarse=False,
                 time_film="none",                  # E9: 'all' = todas las etapas, 'dec' = E9b
                 multiscale=False,                  # E10: la rama gruesa entra en los 3 niveles
                 global_vector=False,               # E10b: resumen global en el bottleneck
                 dropout=0.0,                       # E11: Dropout2d tras cada bloque residual
                 latlon=True,                       # E11: False quita los canales lat/lon
                 sun=0,                             # E14: 1 = insolación, 2 = + cos(cenit); por frame
                 valley=False,                      # E16: 6 canales estáticos de profundidad de valle
                 sx=False,                          # E19: 3 canales de abrigo/exposición por muestra
                 stability=False,                   # E25: canal q por frame + 3 índices para la FiLM
                 ridge_input=False,                 # E27b: la predicción del ridge de t como 4 canales
                 attention_heads=0,                 # A1: self-attention en el cuello (0 = sin ella)
                 block="res",                       # A2: 'convnext' cambia los bloques de la U-Net
                 split_decoders=False,              # A3: un decodificador para RH, otro T y otro U,V
                 run_state=False):                  # E57: 8 canales con el estado de la corrida del día
        super().__init__()
        assert block in ("res", "convnext")
        assert not split_decoders or time_film == "none", "no implementados juntos"
        self.split_decoders = split_decoders
        self.uses_sun, self.uses_valley, self.uses_sx, self.uses_stability = sun, valley, sx, stability
        assert not stability or time_film != "none", "E25 necesita la FiLM"
        self.n_index = N_STABILITY if stability else 0     # mapas constantes al final: solo para la FiLM
        n_stability = N_STABILITY_CHANNELS if stability else 0
        n_sx = N_SX if sx else 0
        n_valley = N_VALLEY if valley else 0
        self.uses_ridge_input = ridge_input
        n_ridge = 4 if ridge_input else 0
        self.uses_state = run_state
        n_state = N_STATE if run_state else 0
        assert coarse or not (multiscale or global_vector), "E10 se construye sobre E8"
        assert time_film in ("none", "all", "dec")
        self.multiscale, self.latlon = multiscale, latlon
        self.uses_coarse = coarse                   # E8: rama gruesa sobre el GFS completo
        self.uses_context, self.uses_history, self.uses_run = context, history, run_memory
        self.uses_lead = lead                       # E7b: solo el canal "lead", un canal por frame
        assert orography + history + run_memory + lead <= 1, "no implementados juntos"
        n_history = N_HISTORY if history else 0
        n_run = N_RUN_CHANNELS if run_memory else 0     # 1 por frame (lead) + 13 por muestra
        self.in_channels = in_channels
        self.uses_orography, self.base = orography, base
        self.uses_climatology = in_channels - (2 if orography else 0) - n_history - n_run - lead - sun - n_valley - n_sx - n_stability - n_ridge - n_state == 20
        self.frames = frames                        # 3 = solo t-1, t, t+1
        # Canales finales que no cambian con el frame: curvatura o memorias por muestra.
        self.extra_static = (1 if orography else 0) + n_history + (N_RUN_MEMORY if run_memory else 0) + n_valley + n_sx + n_ridge + n_state
        c1, c2, c3 = channels
        n_blocks = 8 + bottleneck_blocks
        rates = iter(torch.linspace(0, drop_path_rate, n_blocks).tolist())

        block_class = ResBlock2D if block == "res" else ConvNeXtBlock

        def blocks(width, count):
            return nn.Sequential(*[block_class(width, next(rates), dropout) for _ in range(count)])

        # Todo canal que no es estático cambia con el frame: se apila una vez por frame.
        n_static = 8 + self.extra_static
        # Features de la rama gruesa: 64 a la entrada, o 16 por nivel si es multiescala.
        n_coarse = (16 if multiscale else 64) if coarse else 0
        dropped = 0 if latlon else 2
        self.stem = _conv_norm((in_channels - n_static - self.n_index) * frames + n_static - dropped + n_coarse, c1,
                               stride=1)
        self.encoder1 = blocks(c1, 2)
        self.down1 = _conv_norm(c1, c2, stride=2)
        self.encoder2 = blocks(c2, 2)
        self.down2 = _conv_norm(c2, c3, stride=2)
        self.bottleneck = blocks(c3, bottleneck_blocks)
        if split_decoders:
            def decoder_blocks(width, count):
                return nn.Sequential(*[block_class(width, 0.0, dropout) for _ in range(count)])

            self.decoders = nn.ModuleList([Decoder(channels, decoder_blocks, n) for n in SPLIT_OUTPUTS])
        else:
            self.up2 = nn.Conv2d(c3, c2, 1)
            self.merge2 = nn.Conv2d(2 * c2, c2, 1)       # tras concatenar el skip
            self.decoder2 = blocks(c2, 2)
            self.up1 = nn.Conv2d(c2, c1, 1)
            self.merge1 = nn.Conv2d(2 * c1, c1, 1)
            self.decoder1 = blocks(c1, 2)
            self.head = Head(c1)
            nn.init.zeros_(self.head.out.weight)
            nn.init.zeros_(self.head.out.bias)
        # E31 (base "td"): C[0] es la escala del residual de Td, propia del train: se guarda con los pesos.
        self.register_buffer("C", torch.tensor(RESIDUAL_SCALE, dtype=torch.float32).view(1, 4, 1, 1),
                             persistent=base == "td")
        # Se crea al final: así el resto de la red se inicializa igual que sin contexto.
        if context:
            self.gfs_context = GFSContext(c3)
        if coarse:
            self.coarse_branch = CoarseBranch(dropout=dropout)
        if multiscale:
            self.coarse_proj = nn.ModuleList([nn.Conv2d(64, 16, 1) for _ in range(3)])
            self.coarse_merge2 = nn.Conv2d(c2 + 16, c2, 1)
            self.coarse_merge3 = nn.Conv2d(c3 + 16, c3, 1)
        if global_vector:
            # 64 (media de la rama gruesa) + media y desv. espacial de los 20 canales GFS.
            self.global_mlp = nn.Sequential(nn.Linear(64 + 40, 16), nn.GELU(), nn.Linear(16, 32),
                                            nn.GELU(), nn.Linear(32, c3))
            nn.init.zeros_(self.global_mlp[4].weight)
            nn.init.zeros_(self.global_mlp[4].bias)
        if time_film != "none":
            widths = {"bottleneck": c3, "dec2": c2, "dec1": c1}
            if time_film == "all":
                widths.update({"enc1": c1, "enc2": c2})
                if coarse:
                    widths["coarse"] = 64
            self.time_film = TimeFiLM(widths, self.n_index)
        # Al final, como el contexto: el resto de la red se inicializa igual que sin atención.
        if attention_heads:
            self.attention = BottleneckAttention(c3, (HALO_SHAPE[0] // 4, HALO_SHAPE[1] // 4), attention_heads)

    def forward(self, x, context=None, interp=None, crop=None):
        """crop = (offsets (B, 2), (alto, ancho)): entrenamiento por parches; devuelve el parche."""
        assert x.shape[1:] == (self.in_channels, N_FRAMES, *HALO_SHAPE), x.shape
        # Canales 0-7 y desde el 16 (climatología, forzamiento w) son dinámicos; 8-15 y,
        # si hay, el último (curvatura) son del terreno.
        top = self.in_channels - self.n_index      # después de aquí solo van los índices de la FiLM
        end = top - self.extra_static
        first = N_FRAMES // 2 - self.frames // 2
        window = slice(first, first + self.frames)
        dynamic = torch.cat([x[:, :8, window], x[:, 16:end, window]], dim=1).flatten(1, 2)
        static = torch.cat([x[:, 8:16, 0], x[:, end:top, 0]], dim=1)
        if not self.latlon:                           # canales 14 y 15 = lat y lon
            static = torch.cat([static[:, :6], static[:, 8:]], dim=1)
        # Hora local de t: canales 6 y 7 del frame central, iguales en todos los píxeles.
        hour = x[:, 6:8, N_FRAMES // 2, 0, 0]
        extra = x[:, top:, N_FRAMES // 2, 0, 0] if self.n_index else None
        film = self.time_film(hour, extra) if hasattr(self, "time_film") else {}
        fine = None
        if self.uses_coarse:
            fine, grid = self.coarse_branch(context, hour, interp, film.get("coarse"))
        if crop is not None:
            # La rama gruesa vio la grilla GFS completa; aquí solo se recorta su remuestreo.
            dynamic, static = crop_patches(dynamic, *crop), crop_patches(static, *crop)
            fine = None if fine is None else crop_patches(fine, *crop)

        inputs = [dynamic, static]
        if self.uses_coarse:
            inputs.append(self.coarse_proj[0](fine) if self.multiscale else fine)
        s1 = run_blocks(self.encoder1, self.stem(torch.cat(inputs, dim=1)), film.get("enc1"))     # (c1, H, W)
        h = self.down1(s1)
        if self.multiscale:
            # Los píxeles pares de la grilla fina son los centros del nivel 2: mismas coordenadas.
            h = self.coarse_merge2(torch.cat([h, self.coarse_proj[1](fine[:, :, ::2, ::2])], dim=1))
        s2 = run_blocks(self.encoder2, h, film.get("enc2"))                                       # (c2, H/2, W/2)
        h = self.down2(s2)
        if "bottleneck" in film:
            h = modulate(h, film["bottleneck"])
        if self.multiscale:
            h = self.coarse_merge3(torch.cat([h, self.coarse_proj[2](fine[:, :, ::4, ::4])], dim=1))
        h = run_blocks(self.bottleneck, h, film.get("bottleneck"))                                # (c3, H/4, W/4)
        if hasattr(self, "attention"):
            h = self.attention(h)
        if self.uses_context:
            gamma, beta = self.gfs_context(context)
            h = h * (1 + gamma) + beta
        if hasattr(self, "global_mlp"):
            summary = torch.cat([grid.mean(dim=(2, 3)), context.mean(dim=(2, 3)).to(grid.dtype),
                                 context.std(dim=(2, 3), correction=0).to(grid.dtype)], dim=1)
            h = h + self.global_mlp(summary)[:, :, None, None]
        if self.split_decoders:
            z = torch.cat([decoder(h, s2, s1) for decoder in self.decoders], dim=1)
        else:
            h = self.up2(F.interpolate(h, scale_factor=2, mode="bilinear", align_corners=False))
            h = run_blocks(self.decoder2, self.merge2(torch.cat([h, s2], dim=1)), film.get("dec2"))
            h = self.up1(F.interpolate(h, scale_factor=2, mode="bilinear", align_corners=False))
            h = run_blocks(self.decoder1, self.merge1(torch.cat([h, s1], dim=1)), film.get("dec1"))
            z = self.head(h)
        return z if crop is not None else z[:, :, CROP_ROWS, CROP_COLS]

    def reconstruct(self, z, G):
        result = G + self.C * z.float()
        if self.base == "td":
            # E31: el canal 0 es Td; la RH sale de Td y de la T predicha.
            rh = relative_humidity(result[:, 0], result[:, 1]).clamp(0.0, 100.0)
            result = torch.cat([rh[:, None], result[:, 1:]], dim=1)
        return result


def build_model(arch="taut", **kwargs):
    """Crea el modelo a partir de lo guardado en config.json ('taut' por defecto)."""
    return LiteUNet(**kwargs) if arch == "lite" else TAUTLite(**kwargs)


def parameter_report(model):
    """Parámetros entrenables por componente (hijos directos del modelo)."""
    return {name: sum(p.numel() for p in child.parameters()) for name, child in model.named_children()}

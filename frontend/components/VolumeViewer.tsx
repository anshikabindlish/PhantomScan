'use client';

/**
 * VolumeViewer — renders a CT volume via VTK.js WebGL volume rendering.
 *
 * Tasks 12.1 + 12.2:
 *  - Fetches the NRRD volume from volumeUrl(id), parses it, and builds a
 *    vtkVolumeMapper + vtkVolume pipeline with W:400 / L:40 soft-tissue defaults.
 *  - When maskUrl is non-null, loads a second vtkImageData for the mask and
 *    renders voxels with value 1 as red at opacity 0.4.
 *  - Shows a loading indicator while fetching, an error message on failure.
 *
 * Requirements: 7.1, 7.2, 7.5, 7.6, 7.7, 7.8
 */

import { useEffect, useRef, useState } from 'react';

// nrrd-js is a CommonJS module; import the parse function via require inside
// the client-side effect so it only runs in the browser.
// eslint-disable-next-line @typescript-eslint/no-require-imports
const nrrd = require('nrrd-js') as {
  parse: (buffer: ArrayBuffer) => {
    data: ArrayBufferView;
    sizes: number[];
    // 'spacings' is a flat array; 'spaceDirections' is an array of vectors.
    // The backend fixtures use spaceDirections (space directions field).
    spacings?: number[];
    spaceDirections?: Array<number[] | null>;
    spaceOrigin?: number[];
  };
};

type Props = {
  id: string;
  volumeUrl: string;
  maskUrl: string | null;
};

// Window/level soft-tissue defaults (W:400, L:40)
const WINDOW = 400;
const LEVEL = 40;

/**
 * Derive per-axis spacing from an NRRD parsed object.
 * Prefers the `spacings` flat array; falls back to the diagonal magnitude of
 * each `spaceDirections` vector (what the backend fixtures use).
 */
function extractSpacing(parsed: {
  spacings?: number[];
  spaceDirections?: Array<number[] | null>;
}): [number, number, number] {
  if (parsed.spacings && parsed.spacings.length >= 3) {
    return [parsed.spacings[0], parsed.spacings[1], parsed.spacings[2]];
  }
  if (parsed.spaceDirections && parsed.spaceDirections.length >= 3) {
    return parsed.spaceDirections.map((v) =>
      v ? Math.sqrt(v.reduce((s, x) => s + x * x, 0)) : 1,
    ) as [number, number, number];
  }
  return [1, 1, 1];
}

export function VolumeViewer({ id: _id, volumeUrl, maskUrl }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!containerRef.current) return;

    // Abort controller so we can cancel if the component unmounts mid-fetch.
    const controller = new AbortController();
    let cleanupFn: (() => void) | null = null;

    async function init() {
      try {
        setLoading(true);
        setError(null);

        // ── Lazy-import VTK.js (browser only) ──────────────────────────────
        const [
          vtkRenderWindow,
          vtkOpenGLRenderWindow,
          vtkRenderer,
          vtkRenderWindowInteractor,
          vtkInteractorStyleTrackballCamera,
          vtkVolume,
          vtkVolumeMapper,
          vtkVolumeProperty,
          vtkColorTransferFunction,
          vtkPiecewiseFunction,
          vtkImageData,
          vtkDataArray,
        ] = await Promise.all([
          import('@kitware/vtk.js/Rendering/Core/RenderWindow').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Rendering/OpenGL/RenderWindow').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Rendering/Core/Renderer').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Rendering/Core/RenderWindowInteractor').then(
            (m) => m.default,
          ),
          import(
            '@kitware/vtk.js/Interaction/Style/InteractorStyleTrackballCamera'
          ).then((m) => m.default),
          import('@kitware/vtk.js/Rendering/Core/Volume').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Rendering/Core/VolumeMapper').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Rendering/Core/VolumeProperty').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Rendering/Core/ColorTransferFunction').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Common/DataModel/PiecewiseFunction').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Common/DataModel/ImageData').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Common/Core/DataArray').then(
            (m) => m.default,
          ),
        ]);

        // Register the volume rendering profile (OpenGL + WebGPU backends).
        await import('@kitware/vtk.js/Rendering/Profiles/Volume');

        if (controller.signal.aborted) return;

        // ── Fetch and parse the NRRD volume ─────────────────────────────────
        const fetchVolume = await fetch(volumeUrl, {
          signal: controller.signal,
        });
        if (!fetchVolume.ok) {
          throw new Error(
            `Failed to load volume: HTTP ${fetchVolume.status} ${fetchVolume.statusText}`,
          );
        }
        const volumeBuffer = await fetchVolume.arrayBuffer();

        if (controller.signal.aborted) return;

        const volumeNrrd = nrrd.parse(volumeBuffer);

        // ── Build vtkImageData for the volume ────────────────────────────────
        const volumeImageData = vtkImageData.newInstance();
        const [ni, nj, nk] = volumeNrrd.sizes;
        volumeImageData.setDimensions(ni, nj, nk);

        volumeImageData.setSpacing(extractSpacing(volumeNrrd));
        if (volumeNrrd.spaceOrigin && volumeNrrd.spaceOrigin.length >= 3) {
          volumeImageData.setOrigin(volumeNrrd.spaceOrigin as [number, number, number]);
        }

        // Determine VTK data type string from the TypedArray constructor.
        const rawData = volumeNrrd.data as
          | Int16Array
          | Int8Array
          | Uint8Array
          | Uint16Array
          | Int32Array
          | Float32Array
          | Float64Array;
        const dataTypeMap: Record<string, string> = {
          Int8Array: 'Int8Array',
          Uint8Array: 'Uint8Array',
          Int16Array: 'Int16Array',
          Uint16Array: 'Uint16Array',
          Int32Array: 'Int32Array',
          Uint32Array: 'Uint32Array',
          Float32Array: 'Float32Array',
          Float64Array: 'Float64Array',
        };
        const typeName =
          dataTypeMap[rawData.constructor.name] ?? 'Float32Array';

        const scalars = vtkDataArray.newInstance({
          name: 'Scalars',
          values: rawData,
          numberOfComponents: 1,
          dataType: typeName,
        });
        volumeImageData.getPointData().setScalars(scalars);

        // ── Compute scalar range for window/level ─────────────────────────
        const scalarRange = scalars.getRange();
        const lo = scalarRange[0];
        const hi = scalarRange[1];
        // W:400, L:40 → lower = L - W/2, upper = L + W/2
        const wlLower = LEVEL - WINDOW / 2; // -160
        const wlUpper = LEVEL + WINDOW / 2; // 240

        // ── Colour transfer function (greyscale ramp in CT HU range) ────────
        const ctf = vtkColorTransferFunction.newInstance();
        ctf.addRGBPoint(lo, 0, 0, 0);
        ctf.addRGBPoint(wlLower, 0, 0, 0);
        ctf.addRGBPoint(wlUpper, 1, 1, 1);
        ctf.addRGBPoint(hi, 1, 1, 1);

        // ── Opacity transfer function (W:400, L:40 soft-tissue ramp) ────────
        const ofun = vtkPiecewiseFunction.newInstance();
        ofun.addPoint(lo, 0);
        ofun.addPoint(wlLower, 0);
        ofun.addPoint(wlUpper, 0.9);
        ofun.addPoint(hi, 1);

        // ── Volume property ─────────────────────────────────────────────────
        const volumeProperty = vtkVolumeProperty.newInstance();
        volumeProperty.setRGBTransferFunction(0, ctf);
        volumeProperty.setScalarOpacity(0, ofun);
        volumeProperty.setScalarOpacityUnitDistance(0, 4.5);
        volumeProperty.setInterpolationTypeToLinear();

        // ── Volume mapper + volume actor ────────────────────────────────────
        const volumeMapper = vtkVolumeMapper.newInstance();
        volumeMapper.setInputData(volumeImageData);
        volumeMapper.setSampleDistance(0.7);

        const volumeActor = vtkVolume.newInstance();
        volumeActor.setMapper(volumeMapper);
        volumeActor.setProperty(volumeProperty);

        // ── Renderer / RenderWindow setup ────────────────────────────────────
        const renderer = vtkRenderer.newInstance({ background: [0.1, 0.1, 0.1] });
        renderer.addVolume(volumeActor);

        const renderWindow = vtkRenderWindow.newInstance();
        renderWindow.addRenderer(renderer);

        const glWindow = vtkOpenGLRenderWindow.newInstance();
        glWindow.setContainer(containerRef.current!);
        const { width, height } =
          containerRef.current!.getBoundingClientRect();
        glWindow.setSize(
          Math.max(1, Math.floor(width)),
          Math.max(1, Math.floor(height)),
        );
        renderWindow.addView(glWindow);

        const interactor = vtkRenderWindowInteractor.newInstance();
        const style = vtkInteractorStyleTrackballCamera.newInstance();
        interactor.setInteractorStyle(style);
        interactor.setView(glWindow);
        interactor.initialize();
        interactor.bindEvents(containerRef.current!);

        // ── Mask overlay (task 12.2) ─────────────────────────────────────────
        if (maskUrl) {
          const fetchMask = await fetch(maskUrl, {
            signal: controller.signal,
          });
          if (fetchMask.ok) {
            const maskBuffer = await fetchMask.arrayBuffer();

            if (!controller.signal.aborted) {
              const maskNrrd = nrrd.parse(maskBuffer);
              const [mi, mj, mk] = maskNrrd.sizes;

              const maskImageData = vtkImageData.newInstance();
              maskImageData.setDimensions(mi, mj, mk);
              maskImageData.setSpacing(extractSpacing(maskNrrd));
              if (maskNrrd.spaceOrigin && maskNrrd.spaceOrigin.length >= 3) {
                maskImageData.setOrigin(maskNrrd.spaceOrigin as [number, number, number]);
              }

              const maskRaw = maskNrrd.data as Uint8Array | Int16Array;
              const maskTypeName =
                dataTypeMap[maskRaw.constructor.name] ?? 'Uint8Array';
              const maskScalars = vtkDataArray.newInstance({
                name: 'MaskScalars',
                values: maskRaw,
                numberOfComponents: 1,
                dataType: maskTypeName,
              });
              maskImageData.getPointData().setScalars(maskScalars);

              // Red colour transfer function: value 1 → red, value 0 → transparent
              const maskCtf = vtkColorTransferFunction.newInstance();
              maskCtf.addRGBPoint(0, 0, 0, 0);
              maskCtf.addRGBPoint(1, 1, 0, 0); // red

              // Opacity: value 0 → 0, value 1 → 0.4
              const maskOfun = vtkPiecewiseFunction.newInstance();
              maskOfun.addPoint(0, 0);
              maskOfun.addPoint(1, 0.4);

              const maskProperty = vtkVolumeProperty.newInstance();
              maskProperty.setRGBTransferFunction(0, maskCtf);
              maskProperty.setScalarOpacity(0, maskOfun);
              maskProperty.setScalarOpacityUnitDistance(0, 1);

              const maskMapper = vtkVolumeMapper.newInstance();
              maskMapper.setInputData(maskImageData);

              const maskActor = vtkVolume.newInstance();
              maskActor.setMapper(maskMapper);
              maskActor.setProperty(maskProperty);

              renderer.addVolume(maskActor);
            }
          }
          // If mask fetch fails we just skip it (non-fatal for the viewer).
        }

        renderer.resetCamera();
        renderWindow.render();

        setLoading(false);

        // Store cleanup function.
        cleanupFn = () => {
          interactor.unbindEvents();
          glWindow.setContainer(null);
          renderWindow.delete();
        };
      } catch (err) {
        if (controller.signal.aborted) return;
        setLoading(false);
        setError(
          err instanceof Error ? err.message : 'Failed to load volume.',
        );
      }
    }

    void init();

    return () => {
      controller.abort();
      cleanupFn?.();
    };
    // volumeUrl and maskUrl change when id changes — re-run only on those.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [volumeUrl, maskUrl]);

  return (
    <div className="relative w-full h-full min-h-64">
      {/* VTK.js renders into this div */}
      <div
        ref={containerRef}
        className="w-full h-full"
        style={{ background: '#1a1a1a' }}
      />

      {/* Loading overlay */}
      {loading && (
        <div className="absolute inset-0 flex items-center justify-center bg-gray-900/80">
          <div className="flex flex-col items-center gap-2 text-gray-300">
            <svg
              className="animate-spin h-8 w-8"
              xmlns="http://www.w3.org/2000/svg"
              fill="none"
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <circle
                className="opacity-25"
                cx="12"
                cy="12"
                r="10"
                stroke="currentColor"
                strokeWidth="4"
              />
              <path
                className="opacity-75"
                fill="currentColor"
                d="M4 12a8 8 0 018-8v8z"
              />
            </svg>
            <span className="text-sm">Loading volume…</span>
          </div>
        </div>
      )}

      {/* Error overlay */}
      {error && (
        <div className="absolute inset-0 flex items-center justify-center bg-gray-900/90 p-4">
          <p className="text-red-400 text-sm text-center">{error}</p>
        </div>
      )}
    </div>
  );
}

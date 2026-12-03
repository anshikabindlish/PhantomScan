'use client';

/**
 * SliceViewers — renders three orthogonal 2D slice planes via VTK.js.
 *
 * Task 12.3:
 *  - Axial:   SlicingMode.K, driven by activeSliceIndex
 *  - Coronal: SlicingMode.J, fixed to mid-slice on mount
 *  - Sagittal: SlicingMode.I, fixed to mid-slice on mount
 *  - Updates only the axial mapper's setKSlice when activeSliceIndex changes.
 *
 * Requirements: 7.3, 7.4
 */

import { useEffect, useRef, useState } from 'react';

// nrrd-js is a CommonJS module; runs only in the browser.
// eslint-disable-next-line @typescript-eslint/no-require-imports
const nrrd = require('nrrd-js') as {
  parse: (buffer: ArrayBuffer) => {
    data: ArrayBufferView;
    sizes: number[];
    spacings?: number[];
    spaceDirections?: Array<number[] | null>;
    spaceOrigin?: number[];
  };
};

type Props = {
  volumeUrl: string;
  activeSliceIndex: number;
};

/** Derive per-axis spacing from NRRD parsed object. */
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

export function SliceViewers({ volumeUrl, activeSliceIndex }: Props) {
  const axialRef = useRef<HTMLDivElement>(null);
  const coronalRef = useRef<HTMLDivElement>(null);
  const sagittalRef = useRef<HTMLDivElement>(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Keep a stable ref to the axial mapper so we can update kSlice without
  // re-mounting the VTK pipeline.
  const axialMapperRef = useRef<{
    setKSlice: (k: number) => void;
    getRenderWindow: () => { render: () => void } | null;
  } | null>(null);

  // Store cleanup functions from the VTK init phase.
  const cleanupRef = useRef<(() => void) | null>(null);

  // ── Phase 1: initialise the VTK pipeline once (on volumeUrl change) ──────
  useEffect(() => {
    const controller = new AbortController();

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
          vtkInteractorStyleImage,
          vtkImageSlice,
          vtkImageMapper,
          vtkImageProperty,
          vtkImageData,
          vtkDataArray,
          { SlicingMode },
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
            '@kitware/vtk.js/Interaction/Style/InteractorStyleImage'
          ).then((m) => m.default),
          import('@kitware/vtk.js/Rendering/Core/ImageSlice').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Rendering/Core/ImageMapper').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Rendering/Core/ImageProperty').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Common/DataModel/ImageData').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Common/Core/DataArray').then(
            (m) => m.default,
          ),
          import(
            '@kitware/vtk.js/Rendering/Core/ImageMapper/Constants'
          ),
        ]);

        // Register slice-view rendering profile.
        await import('@kitware/vtk.js/Rendering/Profiles/All');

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
        const [ni, nj, nk] = volumeNrrd.sizes;

        // ── Build vtkImageData ───────────────────────────────────────────────
        const imageData = vtkImageData.newInstance();
        imageData.setDimensions(ni, nj, nk);
        imageData.setSpacing(extractSpacing(volumeNrrd));
        if (volumeNrrd.spaceOrigin && volumeNrrd.spaceOrigin.length >= 3) {
          imageData.setOrigin(
            volumeNrrd.spaceOrigin as [number, number, number],
          );
        }

        const rawData = volumeNrrd.data as
          | Int16Array
          | Int8Array
          | Uint8Array
          | Int32Array
          | Float32Array;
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
        imageData.getPointData().setScalars(scalars);

        // Window/level property shared across all three views.
        const makeProperty = () => {
          const prop = vtkImageProperty.newInstance();
          prop.setColorWindow(400);
          prop.setColorLevel(40);
          return prop;
        };

        // ── Helper to build one slice panel ───────────────────────────────
        function buildSlicePanel(
          container: HTMLDivElement,
          mode: typeof SlicingMode[keyof typeof SlicingMode],
          sliceIndex: number,
        ) {
          const mapper = vtkImageMapper.newInstance();
          mapper.setInputData(imageData);
          mapper.setSlicingMode(mode as Parameters<typeof mapper.setSlicingMode>[0]);

          if (mode === SlicingMode.K) mapper.setKSlice(sliceIndex);
          else if (mode === SlicingMode.J) mapper.setJSlice(sliceIndex);
          else if (mode === SlicingMode.I) mapper.setISlice(sliceIndex);

          const actor = vtkImageSlice.newInstance();
          actor.setMapper(mapper);
          actor.setProperty(makeProperty());

          const renderer = vtkRenderer.newInstance({
            background: [0.05, 0.05, 0.05],
          });
          renderer.addActor(actor);
          renderer.resetCamera();

          const rw = vtkRenderWindow.newInstance();
          rw.addRenderer(renderer);

          const glWin = vtkOpenGLRenderWindow.newInstance();
          glWin.setContainer(container);
          const { width, height } = container.getBoundingClientRect();
          glWin.setSize(
            Math.max(1, Math.floor(width)),
            Math.max(1, Math.floor(height)),
          );
          rw.addView(glWin);

          const interactor = vtkRenderWindowInteractor.newInstance();
          const style = vtkInteractorStyleImage.newInstance();
          interactor.setInteractorStyle(style);
          interactor.setView(glWin);
          interactor.initialize();
          interactor.bindEvents(container);

          rw.render();

          return {
            mapper,
            renderWindow: rw,
            glWindow: glWin,
            interactor,
          };
        }

        const midJ = Math.floor(nj / 2);
        const midI = Math.floor(ni / 2);

        const axialPanel = buildSlicePanel(
          axialRef.current!,
          SlicingMode.K,
          activeSliceIndex,
        );
        const coronalPanel = buildSlicePanel(
          coronalRef.current!,
          SlicingMode.J,
          midJ,
        );
        const sagittalPanel = buildSlicePanel(
          sagittalRef.current!,
          SlicingMode.I,
          midI,
        );

        // Expose axial mapper for the activeSliceIndex effect below.
        axialMapperRef.current = {
          setKSlice: (k: number) => axialPanel.mapper.setKSlice(k),
          getRenderWindow: () => axialPanel.renderWindow,
        };

        setLoading(false);

        cleanupRef.current = () => {
          axialPanel.interactor.unbindEvents();
          coronalPanel.interactor.unbindEvents();
          sagittalPanel.interactor.unbindEvents();
          axialPanel.glWindow.setContainer(null);
          coronalPanel.glWindow.setContainer(null);
          sagittalPanel.glWindow.setContainer(null);
          axialPanel.renderWindow.delete();
          coronalPanel.renderWindow.delete();
          sagittalPanel.renderWindow.delete();
          axialMapperRef.current = null;
        };
      } catch (err) {
        if (controller.signal.aborted) return;
        setLoading(false);
        setError(
          err instanceof Error ? err.message : 'Failed to load slice views.',
        );
      }
    }

    void init();

    return () => {
      controller.abort();
      cleanupRef.current?.();
      cleanupRef.current = null;
    };
    // Re-run only when volumeUrl changes (not on slice index change).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [volumeUrl]);

  // ── Phase 2: update axial slice on index change (no VTK re-mount) ─────────
  useEffect(() => {
    const m = axialMapperRef.current;
    if (!m) return;
    m.setKSlice(activeSliceIndex);
    m.getRenderWindow()?.render();
  }, [activeSliceIndex]);

  return (
    <div className="grid grid-rows-3 gap-1 w-full h-full min-h-64 relative">
      {/* Axial */}
      <div className="relative">
        <span className="absolute top-1 left-1 z-10 text-xs text-gray-400 bg-gray-900/60 px-1 rounded">
          Axial
        </span>
        <div ref={axialRef} className="w-full h-full" style={{ background: '#0d0d0d' }} />
      </div>

      {/* Coronal */}
      <div className="relative">
        <span className="absolute top-1 left-1 z-10 text-xs text-gray-400 bg-gray-900/60 px-1 rounded">
          Coronal
        </span>
        <div ref={coronalRef} className="w-full h-full" style={{ background: '#0d0d0d' }} />
      </div>

      {/* Sagittal */}
      <div className="relative">
        <span className="absolute top-1 left-1 z-10 text-xs text-gray-400 bg-gray-900/60 px-1 rounded">
          Sagittal
        </span>
        <div ref={sagittalRef} className="w-full h-full" style={{ background: '#0d0d0d' }} />
      </div>

      {/* Loading overlay */}
      {loading && (
        <div className="absolute inset-0 flex items-center justify-center bg-gray-900/80 z-20">
          <div className="flex flex-col items-center gap-2 text-gray-300">
            <svg
              className="animate-spin h-6 w-6"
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
            <span className="text-xs">Loading slices…</span>
          </div>
        </div>
      )}

      {error && (
        <div className="absolute inset-0 flex items-center justify-center bg-gray-900/90 z-20 p-4">
          <p className="text-red-400 text-xs text-center">{error}</p>
        </div>
      )}
    </div>
  );
}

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

import { parseNrrd } from '@/lib/nrrd';

type Props = {
  volumeUrl: string;
  activeSliceIndex: number;
  maskUrl?: string | null;
};

export function SliceViewers({ volumeUrl, activeSliceIndex, maskUrl }: Props) {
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

  // ── Phase 1: initialise the VTK pipeline once (on volumeUrl / maskUrl change) ──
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
          vtkColorTransferFunction,
          vtkPiecewiseFunction,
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
          import('@kitware/vtk.js/Rendering/Core/ColorTransferFunction').then(
            (m) => m.default,
          ),
          import('@kitware/vtk.js/Common/DataModel/PiecewiseFunction').then(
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

        const volumeNrrd = await parseNrrd(volumeBuffer);
        const [ni, nj, nk] = volumeNrrd.sizes;

        // ── Build vtkImageData for CT ────────────────────────────────────────
        const imageData = vtkImageData.newInstance();
        imageData.setDimensions(ni, nj, nk);
        imageData.setSpacing(volumeNrrd.spacing);
        imageData.setOrigin(volumeNrrd.origin);

        const rawData = volumeNrrd.data;
        const typeName = rawData instanceof Int16Array ? 'Int16Array' : 'Uint8Array';

        const scalars = vtkDataArray.newInstance({
          name: 'Scalars',
          values: rawData,
          numberOfComponents: 1,
          dataType: typeName,
        });
        imageData.getPointData().setScalars(scalars);

        // ── Optionally fetch and parse the mask NRRD ─────────────────────────
        let maskImageData: ReturnType<typeof vtkImageData.newInstance> | null = null;
        if (maskUrl) {
          const fetchMask = await fetch(maskUrl, { signal: controller.signal });
          if (fetchMask.ok) {
            const maskBuffer = await fetchMask.arrayBuffer();
            if (!controller.signal.aborted) {
              const maskNrrd = await parseNrrd(maskBuffer);
              maskImageData = vtkImageData.newInstance();
              maskImageData.setDimensions(maskNrrd.sizes[0], maskNrrd.sizes[1], maskNrrd.sizes[2]);
              maskImageData.setSpacing(maskNrrd.spacing);
              maskImageData.setOrigin(maskNrrd.origin);
              const maskRaw = maskNrrd.data;
              const maskTypeName = maskRaw instanceof Int16Array ? 'Int16Array' : 'Uint8Array';
              const maskScalars = vtkDataArray.newInstance({
                name: 'MaskScalars',
                values: maskRaw,
                numberOfComponents: 1,
                dataType: maskTypeName,
              });
              maskImageData.getPointData().setScalars(maskScalars);
            }
          }
        }

        if (controller.signal.aborted) return;

        // ── Compute volume centre from origin + spacing + sizes ──────────────
        const [ox, oy, oz] = volumeNrrd.origin;
        const [sx, sy, sz] = volumeNrrd.spacing;
        const cx = ox + (ni - 1) * sx * 0.5;
        const cy = oy + (nj - 1) * sy * 0.5;
        const cz = oz + (nk - 1) * sz * 0.5;
        // Offset distance: use the larger of the full extent dimensions so the
        // camera is always well outside the volume.
        const extentX = (ni - 1) * sx;
        const extentY = (nj - 1) * sy;
        const extentZ = (nk - 1) * sz;
        const camDist = Math.max(extentX, extentY, extentZ) * 2;

        // Window/level property for CT slices.
        const makeCTProperty = () => {
          const prop = vtkImageProperty.newInstance();
          prop.setColorWindow(400);
          prop.setColorLevel(40);
          return prop;
        };

        // Mask overlay property: value 1 → red at 50% opacity, value 0 → transparent.
        const makeMaskProperty = () => {
          const prop = vtkImageProperty.newInstance();

          const ctf = vtkColorTransferFunction.newInstance();
          // value 0 → black (transparent via opacity function)
          ctf.addRGBPoint(0, 0, 0, 0);
          // value 1 → red
          ctf.addRGBPoint(1, 1, 0, 0);
          prop.setRGBTransferFunction(0, ctf);

          const ofun = vtkPiecewiseFunction.newInstance();
          ofun.addPoint(0, 0);   // fully transparent
          ofun.addPoint(1, 0.5); // 50 % opaque
          prop.setScalarOpacity(0, ofun);

          return prop;
        };

        // ── Helper to build one slice panel ───────────────────────────────
        function buildSlicePanel(
          container: HTMLDivElement,
          mode: typeof SlicingMode[keyof typeof SlicingMode],
          sliceIndex: number,
          camPos: [number, number, number],
          viewUp: [number, number, number],
        ) {
          const mapper = vtkImageMapper.newInstance();
          mapper.setInputData(imageData);
          mapper.setSlicingMode(mode as Parameters<typeof mapper.setSlicingMode>[0]);

          if (mode === SlicingMode.K) mapper.setKSlice(sliceIndex);
          else if (mode === SlicingMode.J) mapper.setJSlice(sliceIndex);
          else if (mode === SlicingMode.I) mapper.setISlice(sliceIndex);

          const actor = vtkImageSlice.newInstance();
          actor.setMapper(mapper);
          actor.setProperty(makeCTProperty());

          const renderer = vtkRenderer.newInstance({
            background: [0.05, 0.05, 0.05],
          });
          renderer.addActor(actor);

          // ── Mask overlay ──────────────────────────────────────────────────
          if (maskImageData) {
            const maskMapper = vtkImageMapper.newInstance();
            maskMapper.setInputData(maskImageData);
            maskMapper.setSlicingMode(mode as Parameters<typeof mapper.setSlicingMode>[0]);

            if (mode === SlicingMode.K) maskMapper.setKSlice(sliceIndex);
            else if (mode === SlicingMode.J) maskMapper.setJSlice(sliceIndex);
            else if (mode === SlicingMode.I) maskMapper.setISlice(sliceIndex);

            const maskActor = vtkImageSlice.newInstance();
            maskActor.setMapper(maskMapper);
            maskActor.setProperty(makeMaskProperty());

            renderer.addActor(maskActor);
          }

          // ── Configure camera for this view ────────────────────────────────
          const camera = renderer.getActiveCamera();
          camera.setFocalPoint(cx, cy, cz);
          camera.setPosition(camPos[0], camPos[1], camPos[2]);
          camera.setViewUp(viewUp[0], viewUp[1], viewUp[2]);
          camera.setParallelProjection(true);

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

          renderer.resetCamera();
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

        // Axial (K): camera above (+z), view up = +y
        const axialPanel = buildSlicePanel(
          axialRef.current!,
          SlicingMode.K,
          activeSliceIndex,
          [cx, cy, cz + camDist],
          [0, 1, 0],
        );

        // Coronal (J): camera in front (-y), view up = +z
        const coronalPanel = buildSlicePanel(
          coronalRef.current!,
          SlicingMode.J,
          midJ,
          [cx, cy - camDist, cz],
          [0, 0, 1],
        );

        // Sagittal (I): camera to the right (+x), view up = +z
        const sagittalPanel = buildSlicePanel(
          sagittalRef.current!,
          SlicingMode.I,
          midI,
          [cx + camDist, cy, cz],
          [0, 0, 1],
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
    // Re-run only when volumeUrl or maskUrl changes (not on slice index change).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [volumeUrl, maskUrl]);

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

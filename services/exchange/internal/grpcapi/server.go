package grpcapi

import (
	"context"
	"errors"
	"time"

	"github.com/arhaamatiq/datum/services/exchange/internal/db"
	"github.com/arhaamatiq/datum/services/exchange/internal/events"
	"github.com/arhaamatiq/datum/services/exchange/internal/metrics"
	exchangepb "github.com/arhaamatiq/datum/services/exchange/proto"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

type Server struct {
	exchangepb.UnimplementedExchangeServiceServer
	store   *db.Store
	hub     *events.Hub
	metrics *metrics.Collector
}

func NewServer(store *db.Store, hub *events.Hub, m *metrics.Collector) *Server {
	return &Server{store: store, hub: hub, metrics: m}
}

func (s *Server) Health(ctx context.Context, _ *exchangepb.HealthRequest) (*exchangepb.HealthResponse, error) {
	if s.metrics != nil {
		s.metrics.IncGRPCRequest()
	}
	err := s.store.Ping(ctx)
	if err != nil {
		return exchangepb.NewHealthResponse("degraded", false, s.hub.ActiveSubscribers()), nil
	}
	return exchangepb.NewHealthResponse("ok", true, s.hub.ActiveSubscribers()), nil
}

func (s *Server) ListAssemblies(ctx context.Context, req *exchangepb.ListAssembliesRequest) (*exchangepb.ListAssembliesResponse, error) {
	if s.metrics != nil {
		s.metrics.IncGRPCRequest()
	}
	items, err := s.store.ListAssemblies(ctx, req.GetLimit(), req.GetStatusFilter())
	if err != nil {
		return nil, status.Errorf(codes.Internal, "list assemblies: %v", err)
	}
	out := make([]exchangepb.AssemblySummaryData, 0, len(items))
	for _, a := range items {
		curRev := ""
		if a.CurrentRevisionID != nil {
			curRev = *a.CurrentRevisionID
		}
		out = append(out, exchangepb.AssemblySummaryData{
			Id:                a.ID,
			Slug:              a.Slug,
			Name:              a.Name,
			Family:            a.Family,
			Backend:           a.Backend,
			CurrentVersion:    a.CurrentVersion,
			CurrentRevisionId: curRev,
			Status:            a.Status,
		})
	}
	return exchangepb.NewListAssembliesResponse(out), nil
}

func (s *Server) GetComponentImpact(ctx context.Context, req *exchangepb.ImpactRequest) (*exchangepb.ImpactResponse, error) {
	if s.metrics != nil {
		s.metrics.IncGRPCRequest()
	}
	if req.GetAssemblyId() == "" || req.GetComponentKey() == "" {
		return nil, status.Error(codes.InvalidArgument, "assembly_id and component_key are required")
	}
	nodes, err := s.store.GetComponentImpact(ctx, req.GetAssemblyId(), req.GetComponentKey())
	if err != nil {
		return nil, status.Errorf(codes.Internal, "impact query: %v", err)
	}
	out := make([]exchangepb.ImpactNodeData, 0, len(nodes))
	for _, n := range nodes {
		out = append(out, exchangepb.ImpactNodeData{
			ComponentId:    n.ComponentID,
			ComponentKey:   n.ComponentKey,
			ComponentName:  n.ComponentName,
			OwnerGroup:     n.OwnerGroup,
			Material:       n.Material,
			Depth:          n.Depth,
			ConstraintKind: n.ConstraintKind,
			MinClearanceMm: n.MinClearanceMm,
			ToleranceMm:    n.ToleranceMm,
			ImpactPath:     n.ImpactPath,
			ViaParamsJson:  string(n.ViaParams),
		})
	}
	return exchangepb.NewImpactResponse(req.GetAssemblyId(), req.GetComponentKey(), out), nil
}

func (s *Server) CommitRevision(ctx context.Context, req *exchangepb.CommitRevisionRequest) (*exchangepb.CommitRevisionResponse, error) {
	if s.metrics != nil {
		s.metrics.IncGRPCRequest()
	}
	res, err := s.store.CommitRevisionAtomic(ctx, req.GetRevisionId(), req.GetExpectedVersion(), req.GetReviewer(), req.GetComment())
	if err != nil {
		switch {
		case errors.Is(err, db.ErrVersionConflict):
			if s.metrics != nil {
				s.metrics.IncCommitConflict()
			}
			return nil, status.Error(codes.Aborted, err.Error())
		case errors.Is(err, db.ErrNotFound):
			return nil, status.Error(codes.NotFound, err.Error())
		case errors.Is(err, db.ErrInvalidState):
			return nil, status.Error(codes.FailedPrecondition, err.Error())
		default:
			return nil, status.Errorf(codes.Internal, "commit failed: %v", err)
		}
	}
	if s.metrics != nil {
		s.metrics.IncCommitSuccess()
	}
	s.hub.TriggerWakeup()
	return exchangepb.NewCommitRevisionResponse(
		res.RevisionID,
		res.AssemblyID,
		res.NewVersion,
		res.DecisionID,
		res.AuditEventID,
		res.OutboxID,
		res.CommittedAt.UTC().Format(time.RFC3339Nano),
	), nil
}

func (s *Server) RestoreRevision(ctx context.Context, req *exchangepb.RestoreRevisionRequest) (*exchangepb.RestoreRevisionResponse, error) {
	if s.metrics != nil {
		s.metrics.IncGRPCRequest()
	}
	res, err := s.store.RestoreRevisionAtomic(ctx, req.GetAssemblyId(), req.GetTargetRevisionId(), req.GetReviewer(), req.GetComment())
	if err != nil {
		switch {
		case errors.Is(err, db.ErrNotFound):
			return nil, status.Error(codes.NotFound, err.Error())
		case errors.Is(err, db.ErrInvalidState):
			return nil, status.Error(codes.FailedPrecondition, err.Error())
		default:
			return nil, status.Errorf(codes.Internal, "restore failed: %v", err)
		}
	}
	if s.metrics != nil {
		s.metrics.IncRestoreSuccess()
	}
	s.hub.TriggerWakeup()
	prev := ""
	if res.PreviousRevisionID != nil {
		prev = *res.PreviousRevisionID
	}
	return exchangepb.NewRestoreRevisionResponse(
		res.AssemblyID,
		res.RestoredRevisionID,
		prev,
		res.NewVersion,
		res.AuditEventID,
		res.OutboxID,
	), nil
}

func (s *Server) ExecuteChangeRequest(ctx context.Context, req *exchangepb.ExecuteChangeRequestMsg) (*exchangepb.ExecuteChangeResponse, error) {
	if s.metrics != nil {
		s.metrics.IncGRPCRequest()
	}
	res, err := s.store.ExecuteChangeRequest(ctx, req.GetChangeRequestId(), req.GetMode(), req.GetAgentCount(), req.GetBackend())
	if err != nil {
		switch {
		case errors.Is(err, db.ErrRunnerUnavailable):
			s.hub.TriggerWakeup()
			return nil, status.Error(codes.Unavailable, err.Error())
		case errors.Is(err, db.ErrNotFound):
			return nil, status.Error(codes.NotFound, err.Error())
		default:
			return nil, status.Errorf(codes.Internal, "execute failed: %v", err)
		}
	}
	s.hub.TriggerWakeup()
	return exchangepb.NewExecuteChangeResponse(
		res.ExecutionRunID,
		res.ChangeRequestID,
		res.RevisionID,
		res.Status,
		res.ValidationPassed,
	), nil
}

func (s *Server) StreamEvents(req *exchangepb.StreamEventsRequest, stream exchangepb.ExchangeService_StreamEventsServer) error {
	if s.metrics != nil {
		s.metrics.IncGRPCRequest()
	}
	ch, cancel := s.hub.Subscribe(stream.Context(), req.GetLastEventId(), req.GetAssemblyId())
	defer cancel()

	for {
		select {
		case <-stream.Context().Done():
			return stream.Context().Err()
		case ev, open := <-ch:
			if !open {
				return nil
			}
			msg := exchangepb.NewExchangeEventMsg(
				ev.ID,
				ev.EventType,
				ev.AggregateID,
				string(ev.PayloadJSON),
				ev.CreatedAt.UTC().Format(time.RFC3339Nano),
			)
			if err := stream.Send(msg); err != nil {
				return err
			}
		}
	}
}
